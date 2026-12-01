from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

import httpx
from eth_utils import keccak, to_checksum_address

from app.ipfs_client import IPFSClient
from app.receipts import verify_log_head
from app.scanlog import ZERO_HASH


class MonitorAnomaly(ValueError):
    pass


def _bytes32(value: Any, label: str) -> bytes:
    if not isinstance(value, str):
        raise MonitorAnomaly(f"{label} is not a hex string")
    try:
        decoded = bytes.fromhex(value.removeprefix("0x"))
    except ValueError as exc:
        raise MonitorAnomaly(f"{label} is not valid hexadecimal") from exc
    if len(decoded) != 32:
        raise MonitorAnomaly(f"{label} must be 32 bytes")
    return decoded


def verify_publication(
    index: Mapping[str, Any],
    segments: Sequence[Mapping[str, Any]],
    operator_address: str,
) -> dict[int, bytes]:
    try:
        expected_operator = to_checksum_address(operator_address)
        segment_cids = index["segments"]
        if not isinstance(segment_cids, list) or len(segment_cids) != len(segments):
            raise MonitorAnomaly("Index segment list does not match fetched segments")
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, MonitorAnomaly):
            raise
        raise MonitorAnomaly("Malformed published index") from exc

    hashes_by_id = {0: ZERO_HASH}
    previous_hash = ZERO_HASH
    expected_id = 1
    for segment in segments:
        try:
            if segment.get("version") != 1:
                raise MonitorAnomaly("Unsupported scan-log segment version")
            if int(segment["fromId"]) != expected_id:
                raise MonitorAnomaly("Scan-log segment IDs are not contiguous")
            if _bytes32(segment["prevHeadHash"], "prevHeadHash") != previous_hash:
                raise MonitorAnomaly("Scan-log segment does not extend its previous head")
            entries = segment["entries"]
            if not isinstance(entries, list) or not entries:
                raise MonitorAnomaly("Scan-log segment has no entries")

            for entry in entries:
                entry_id = int(entry["id"])
                if entry_id != expected_id:
                    raise MonitorAnomaly("Scan-log entry IDs are not contiguous")
                leaf = _bytes32(entry["leaf"], "leaf")
                entry_hash = _bytes32(entry["entryHash"], "entryHash")
                expected_hash = keccak(previous_hash + leaf)
                if entry_hash != expected_hash:
                    raise MonitorAnomaly(f"Invalid entry hash at ID {entry_id}")
                previous_hash = entry_hash
                hashes_by_id[entry_id] = entry_hash
                expected_id += 1

            if int(segment["toId"]) != expected_id - 1:
                raise MonitorAnomaly("Segment toId does not match its entries")
            segment_head = {
                "headId": int(segment["headId"]),
                "headHash": segment["headHash"],
                "ts": int(segment["headTs"]),
                "signature": segment["headSig"],
            }
            if (
                segment_head["headId"] != expected_id - 1
                or _bytes32(segment_head["headHash"], "segment headHash")
                != previous_hash
                or not verify_log_head(segment_head, expected_operator)
            ):
                raise MonitorAnomaly("Segment head signature or value is invalid")
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, MonitorAnomaly):
                raise
            raise MonitorAnomaly("Malformed scan-log segment") from exc

    index_head = {
        "headId": int(index.get("headId", -1)),
        "headHash": index.get("headHash"),
        "ts": int(index.get("headTs", -1)),
        "signature": index.get("headSig"),
    }
    if (
        index_head["headId"] != expected_id - 1
        or _bytes32(index_head["headHash"], "index headHash") != previous_hash
        or not verify_log_head(index_head, expected_operator)
    ):
        raise MonitorAnomaly("Published index head signature or value is invalid")
    return hashes_by_id


async def _fetch_json(ipfs: IPFSClient, cid: str) -> dict[str, Any]:
    raw = await ipfs.get(cid)
    if raw is None:
        raise RuntimeError(f"IPFS object {cid} was not found")
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"IPFS object {cid} is not valid JSON") from exc
    if not isinstance(value, dict):
        raise RuntimeError(f"IPFS object {cid} is not a JSON object")
    return value


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    temporary_path.write_text(
        json.dumps(value, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary_path.replace(path)


def _record_anomaly(
    evidence_dir: Path,
    anomaly: str,
    old_head: Mapping[str, Any],
    new_head: Mapping[str, Any],
) -> None:
    evidence = {
        "type": "scan-log-fork-or-anomaly",
        "anomaly": anomaly,
        "previousHead": dict(old_head),
        "observedHead": dict(new_head),
    }
    _write_json(evidence_dir / f"fork_{new_head.get('headId', 'unknown')}.json", evidence)


async def monitor_once(
    *,
    operator_address: str,
    ipfs: IPFSClient,
    ipns_name: str | None = None,
    head_url: str | None = None,
    state_path: str | Path = "monitor_state.json",
    evidence_dir: str | Path = "evidence",
) -> int:
    if not ipns_name and not head_url:
        raise ValueError("Provide either an IPNS name or a /log/head URL")

    endpoint_head: dict[str, Any] | None = None
    if head_url:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(head_url)
            response.raise_for_status()
            endpoint_head = response.json()
        if not isinstance(endpoint_head, dict):
            raise RuntimeError("/log/head did not return a JSON object")
        if to_checksum_address(endpoint_head["operator"]) != to_checksum_address(
            operator_address
        ):
            raise MonitorAnomaly("/log/head returned a different operator")
        signed_head = {
            "headId": endpoint_head["headId"],
            "headHash": endpoint_head["headHash"],
            "ts": endpoint_head["ts"],
            "signature": endpoint_head["headSig"],
        }
        if not verify_log_head(signed_head, operator_address):
            raise MonitorAnomaly("/log/head signature is invalid")

    if ipns_name:
        index_cid = await ipfs.resolve_ipns(ipns_name)
        if endpoint_head and endpoint_head.get("indexCid") != index_cid:
            raise MonitorAnomaly("IPNS and /log/head point to different published indexes")
    else:
        index_cid = endpoint_head.get("indexCid")
        if not isinstance(index_cid, str) or not index_cid:
            raise RuntimeError("/log/head has no published index CID yet")

    index = await _fetch_json(ipfs, index_cid)
    cids = index.get("segments")
    if not isinstance(cids, list) or any(not isinstance(cid, str) for cid in cids):
        raise MonitorAnomaly("Published index contains an invalid segment list")
    segments = [await _fetch_json(ipfs, cid) for cid in cids]
    hashes = verify_publication(index, segments, operator_address)

    current_head = {
        "headId": int(index["headId"]),
        "headHash": index["headHash"],
        "ts": int(index["headTs"]),
        "signature": index["headSig"],
    }
    state_file = Path(state_path)
    if state_file.exists():
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Could not read monitor state: {state_file}") from exc
        if not isinstance(state, dict):
            raise RuntimeError("Monitor state must be a JSON object")
    else:
        state = {}

    old_id = int(state.get("headId", 0))
    old_hash = _bytes32(state.get("headHash", "0x" + ZERO_HASH.hex()), "stored headHash")
    if old_id not in hashes or hashes[old_id] != old_hash:
        _record_anomaly(
            Path(evidence_dir),
            "new publication does not extend the previously observed head",
            {
                "headId": old_id,
                "headHash": "0x" + old_hash.hex(),
            },
            current_head,
        )
        return 1

    observed_heads = state.get("observedHeads", {})
    if not isinstance(observed_heads, dict):
        raise RuntimeError("Monitor state observedHeads must be an object")
    if endpoint_head:
        observed_id = int(endpoint_head["headId"])
        observed_hash = _bytes32(endpoint_head["headHash"], "/log/head headHash")
        previous_observation = observed_heads.get(str(observed_id))
        if previous_observation is not None and previous_observation != "0x" + observed_hash.hex():
            _record_anomaly(
                Path(evidence_dir),
                "the same observer received different signed heads at one height",
                {"headId": observed_id, "headHash": previous_observation},
                signed_head,
            )
            return 1
        if observed_id not in hashes or hashes[observed_id] != observed_hash:
            _record_anomaly(
                Path(evidence_dir),
                "/log/head is not represented by the IPFS publication",
                signed_head,
                current_head,
            )
            return 1
        observed_heads[str(observed_id)] = "0x" + observed_hash.hex()

    _write_json(
        state_file,
        {
            "headId": current_head["headId"],
            "headHash": current_head["headHash"],
            "observedHeads": observed_heads,
            "lastLogHeadResponse": endpoint_head,
        },
    )
    return 0


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Verify the published ProdAuth scan log.")
    parser.add_argument("--operator", required=True, help="Expected operator signing address")
    parser.add_argument("--ipns-name", help="IPNS name to resolve")
    parser.add_argument("--head-url", help="Public URL to /api/v1/log/head")
    parser.add_argument("--ipfs-api", default=None, help="IPFS API base URL")
    parser.add_argument("--state", default="monitor_state.json")
    parser.add_argument("--evidence-dir", default="evidence")
    args = parser.parse_args()
    if not args.ipns_name and not args.head_url:
        parser.error("provide --ipns-name or --head-url")
    return args


async def _run(args: argparse.Namespace) -> int:
    try:
        result = await monitor_once(
            operator_address=args.operator,
            ipfs=IPFSClient(api_url=args.ipfs_api),
            ipns_name=args.ipns_name,
            head_url=args.head_url,
            state_path=args.state,
            evidence_dir=args.evidence_dir,
        )
        print("Scan-log monitor: clean" if result == 0 else "Scan-log monitor: anomaly detected")
        return result
    except (httpx.HTTPError, OSError, RuntimeError) as exc:
        print(f"Scan-log monitor fetch error: {exc}", file=sys.stderr)
        return 2
    except MonitorAnomaly as exc:
        print(f"Scan-log monitor anomaly: {exc}", file=sys.stderr)
        return 1


def main() -> None:
    raise SystemExit(asyncio.run(_run(_arguments())))


if __name__ == "__main__":
    main()
