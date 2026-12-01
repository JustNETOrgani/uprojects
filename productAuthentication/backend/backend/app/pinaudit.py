from __future__ import annotations

import argparse
import asyncio
import csv
import logging
import sqlite3
from pathlib import Path

import httpx

from app.chain_client import ChainClient
from app.core.config import settings
from app.ipfs_client import FetchStatus, IPFSClient, cid_to_digest32, digest32_to_cid
from app.scanlog import SQLiteScanLog

logger = logging.getLogger(__name__)


async def audit_digest(ipfs: IPFSClient, digest: bytes) -> dict[str, object]:
    cid = digest32_to_cid(digest)
    urls = list(dict.fromkeys(
        [ipfs.api_url.removesuffix("/api/v0")]
        + [node["url"].rstrip("/") for node in settings.PIN_NODES]
    ))
    pinned: list[str] = []
    missing: list[str] = []
    unavailable: list[str] = []
    async with httpx.AsyncClient(timeout=ipfs.timeout, transport=ipfs.transport) as client:
        for url in urls:
            try:
                response = await client.post(
                    f"{url}/api/v0/pin/ls", params={"arg": cid}
                )
                if response.is_success:
                    keys = response.json().get("Keys", {})
                    if cid in keys:
                        pinned.append(url)
                    else:
                        missing.append(url)
                elif response.status_code in (400, 500) and "not pinned" in response.text.lower():
                    missing.append(url)
                else:
                    response.raise_for_status()
            except (httpx.HTTPError, OSError, ValueError, TypeError) as exc:
                logger.warning("Cannot inspect pin %s on %s: %s", cid, url, exc)
                unavailable.append(url)

    before = len(pinned)
    if before < settings.REPLICATION_MIN:
        logger.warning(
            "IPFS replica count for %s is %s, below minimum %s",
            cid, before, settings.REPLICATION_MIN,
        )
    if missing:
        fetched = await ipfs.fetch_verified(digest)
        if fetched.status == FetchStatus.OK and fetched.data is not None:
            for url in missing:
                try:
                    await ipfs.add_to_node(fetched.data, url, cid)
                    pinned.append(url)
                except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
                    logger.warning("Could not repair pin %s on %s: %s", cid, url, exc)
    return {
        "cid": cid,
        "replicas_before": before,
        "replicas_after": len(pinned),
        "minimum": settings.REPLICATION_MIN,
        "unavailable_nodes": len(unavailable),
    }


def registered_digests(chain: ChainClient) -> set[bytes]:
    digests: set[bytes] = set()
    for product_id in range(1, chain.next_product_id()):
        record = chain.product_record(product_id)
        if record is None:
            raise RuntimeError(f"Product {product_id} is missing from the contract")
        digests.add(record.ipfs_digest)
    return digests


def published_log_digests() -> set[bytes]:
    path = Path(settings.SCANLOG_DB_PATH)
    if not path.exists():
        raise RuntimeError(f"Scan-log database not found: {path}")
    if not settings.SCANLOG_HASH_SALT:
        raise RuntimeError("SCANLOG_HASH_SALT is required to read publication state")
    try:
        state = SQLiteScanLog(path, hash_salt=settings.SCANLOG_HASH_SALT).publication_state()
    except sqlite3.Error as exc:
        raise RuntimeError("Could not read scan-log publication state") from exc
    cids = list(state["segments"])
    if state["index_cid"]:
        cids.append(state["index_cid"])
    return {cid_to_digest32(cid) for cid in cids}


async def main() -> int:
    parser = argparse.ArgumentParser(description="Audit and repair registered IPFS pins.")
    parser.add_argument("--output", default="pin_audit.csv")
    args = parser.parse_args()
    chain = ChainClient.connect()
    digests = registered_digests(chain) | published_log_digests()
    ipfs = IPFSClient()
    rows = [await audit_digest(ipfs, digest) for digest in sorted(digests)]
    with open(args.output, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=["cid", "replicas_before", "replicas_after", "minimum", "unavailable_nodes"],
        )
        writer.writeheader()
        writer.writerows(rows)
    return 1 if any(row["replicas_after"] < settings.REPLICATION_MIN for row in rows) else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(asyncio.run(main()))
