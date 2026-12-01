from __future__ import annotations

import argparse
import asyncio
import hashlib
from pathlib import Path

from app.chain_client import ChainClient
from app.core.config import settings
from app.ipfs_client import IPFSClient, MAX_OBJECT_SIZE, digest32_to_cid
from app.pinaudit import registered_digests


async def recover(archive: Path, digest: bytes, chain: ChainClient, ipfs: IPFSClient) -> str:
    if len(digest) != 32:
        raise ValueError("Digest must be 32 bytes")
    if digest not in registered_digests(chain):
        raise ValueError("Digest is not registered on the configured contract")
    path = archive / f"{digest.hex()}.bin"
    with path.open("rb") as file:
        data = file.read(MAX_OBJECT_SIZE + 1)
    if len(data) > MAX_OBJECT_SIZE or hashlib.sha256(data).digest() != digest:
        raise ValueError("Archive object does not match the registered digest")
    cid = await ipfs.put(data, replicate=False)
    if cid != digest32_to_cid(digest):
        raise ValueError("Recovered CID does not match the registered digest")
    for node in settings.PIN_NODES:
        url = node["url"].rstrip("/")
        if url + "/api/v0" != ipfs.api_url:
            await ipfs.add_to_node(data, url, cid)
    return cid


async def main() -> int:
    parser = argparse.ArgumentParser(description="Restore a registered IPFS object from an archive.")
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--digest", required=True, help="Registered 32-byte digest in hexadecimal")
    args = parser.parse_args()
    try:
        digest = bytes.fromhex(args.digest.removeprefix("0x"))
        cid = await recover(args.archive, digest, ChainClient.connect(), IPFSClient())
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Recovery failed: {exc}\n")
    print(f"Recovered and pinned {cid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
