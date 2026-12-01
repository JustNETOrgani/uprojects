from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import httpx
from eth_utils import to_checksum_address

from app.core.config import settings
from app.ipfs_client import IPFSClient
from app.monitor import _fetch_json, verify_publication
from app.receipts import verify_log_head, verify_receipt


@dataclass(frozen=True)
class Evidence:
    kind: str
    operator: str
    details: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _index_head(index: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "headId": index["headId"],
        "headHash": index["headHash"],
        "ts": index["headTs"],
        "signature": index["headSig"],
    }


def prove_omission(
    receipt: Mapping[str, Any],
    published_index: Mapping[str, Any],
    segments: Sequence[Mapping[str, Any]],
    operator_address: str,
    receipt_domain: Mapping[str, Any],
) -> Evidence | None:
    if not verify_receipt(receipt, operator_address, receipt_domain):
        return None
    try:
        published_head = _index_head(published_index)
        if not verify_log_head(published_head, operator_address):
            return None
        covered_head_id = int(published_head["headId"])
        entry_id = int(receipt["entryId"])
        receipt_head_id = int(receipt["headId"])
        if entry_id <= 0 or covered_head_id < max(entry_id, receipt_head_id):
            return None

        entries_by_id = {
            int(entry["id"]): entry
            for segment in segments
            for entry in segment.get("entries", [])
        }
        published_entry = entries_by_id.get(entry_id)
        if published_entry is not None:
            if str(published_entry.get("entryHash", "")).lower() == str(
                receipt["entryHash"]
            ).lower():
                return None
        return Evidence(
            kind="scan-omission",
            operator=to_checksum_address(operator_address),
            details={
                "claim": "A valid signed receipt is absent or replaced at its published entry ID.",
                "receipt": dict(receipt),
                "publishedIndex": dict(published_index),
                "publishedSegments": [dict(segment) for segment in segments],
                "receiptDomain": dict(receipt_domain),
            },
        )
    except (KeyError, TypeError, ValueError):
        return None


def prove_equivocation(
    receipt_a: Mapping[str, Any],
    receipt_b: Mapping[str, Any],
    operator_address: str,
    receipt_domain: Mapping[str, Any],
) -> Evidence | None:
    if not (
        verify_receipt(receipt_a, operator_address, receipt_domain)
        and verify_receipt(receipt_b, operator_address, receipt_domain)
    ):
        return None
    try:
        same_pid_first = (
            int(receipt_a["pid"]) == int(receipt_b["pid"])
            and bool(receipt_a["isFirst"])
            and bool(receipt_b["isFirst"])
            and int(receipt_a["entryId"]) != int(receipt_b["entryId"])
        )
        same_entry_different_hash = (
            int(receipt_a["entryId"]) == int(receipt_b["entryId"])
            and str(receipt_a["entryHash"]).lower()
            != str(receipt_b["entryHash"]).lower()
        )
        if not (same_pid_first or same_entry_different_hash):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return Evidence(
        kind="scan-equivocation",
        operator=to_checksum_address(operator_address),
        details={
            "claim": (
                "The operator signed incompatible first-scan receipts or two "
                "different entries at the same log position."
            ),
            "receiptA": dict(receipt_a),
            "receiptB": dict(receipt_b),
            "receiptDomain": dict(receipt_domain),
        },
    )


async def _load_segments(
    ipfs: IPFSClient,
    index: Mapping[str, Any],
) -> list[dict[str, Any]]:
    cids = index.get("segments")
    if not isinstance(cids, list) or any(not isinstance(cid, str) for cid in cids):
        raise ValueError("Published index contains an invalid segment list")
    return [await _fetch_json(ipfs, cid) for cid in cids]


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create independently verifiable scan evidence.")
    parser.add_argument("--operator", required=True, help="Expected operator signing address")
    parser.add_argument("--receipt", required=True, help="First signed receipt JSON file")
    parser.add_argument("--receipt-b", help="Second receipt JSON file for equivocation checks")
    parser.add_argument("--index", help="Published index JSON file for omission checks")
    parser.add_argument("--ipfs-api", default=None, help="IPFS API base URL")
    parser.add_argument("--chain-id", type=int, default=1337)
    parser.add_argument("--contract-address", default=settings.CONTRACT_ADDRESS)
    parser.add_argument("--output", default="scan-evidence.json")
    args = parser.parse_args()
    if not args.receipt_b and not args.index:
        parser.error("provide --receipt-b for equivocation or --index for omission")
    if not args.contract_address:
        parser.error("--contract-address is required for receipt validation")
    return args


async def _run(args: argparse.Namespace) -> int:
    receipt = json.loads(Path(args.receipt).read_text(encoding="utf-8"))
    domain = {
        "name": "ProdAuthScanReceipt",
        "version": "1",
        "chainId": args.chain_id,
        "verifyingContract": args.contract_address,
    }
    if args.receipt_b:
        second_receipt = json.loads(Path(args.receipt_b).read_text(encoding="utf-8"))
        evidence = prove_equivocation(
            receipt,
            second_receipt,
            args.operator,
            domain,
        )
    else:
        index = json.loads(Path(args.index).read_text(encoding="utf-8"))
        segments = await _load_segments(IPFSClient(api_url=args.ipfs_api), index)
        try:
            verify_publication(index, segments, args.operator)
        except ValueError:
            # A malformed or broken public chain is itself relevant dispute evidence;
            # omission proof still requires the signed index and a valid receipt.
            if not verify_log_head(_index_head(index), args.operator):
                raise
        evidence = prove_omission(
            receipt,
            index,
            segments,
            args.operator,
            domain,
        )

    if evidence is None:
        print("No omission or equivocation proof was established.")
        return 1
    Path(args.output).write_text(
        json.dumps(evidence.to_dict(), sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {evidence.kind} evidence to {args.output}")
    return 0


def main() -> None:
    try:
        raise SystemExit(asyncio.run(_run(_arguments())))
    except (OSError, ValueError, httpx.HTTPError, RuntimeError) as exc:
        print(f"Could not create scan evidence: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
