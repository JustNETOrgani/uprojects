from __future__ import annotations

import json
import time
from typing import Any, Protocol

from app.ipfs_client import MAX_OBJECT_SIZE
from app.receipts import ReceiptSigner
from app.scanlog import ZERO_HASH, SQLiteScanLog

PUBLISH_EVERY_N = 100
PUBLISH_EVERY_S = 300


class PublicationIPFS(Protocol):
    async def put(self, data: bytes) -> str: ...
    async def ensure_ipns_key(self, name: str) -> str: ...
    async def publish_ipns(
        self, cid: str, key_name: str, lifetime: str, ttl: str
    ) -> str: ...


class LogPublisher:
    def __init__(
        self,
        scanlog: SQLiteScanLog,
        ipfs: PublicationIPFS,
        signer: ReceiptSigner,
        contract_address: str,
        ipns_key_name: str = "scanlog",
        publish_lifetime: str = "24h",
        publish_ttl: str = "1h",
        publish_every_n: int = PUBLISH_EVERY_N,
        publish_every_s: int = PUBLISH_EVERY_S,
    ) -> None:
        self.scanlog = scanlog
        self.ipfs = ipfs
        self.signer = signer
        self.contract_address = contract_address
        self.ipns_key_name = ipns_key_name
        self.publish_lifetime = publish_lifetime
        self.publish_ttl = publish_ttl
        self.publish_every_n = publish_every_n
        self.publish_every_s = publish_every_s

    @staticmethod
    def _canonical_json(value: dict[str, Any]) -> bytes:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")

    def _signed_head(self, head_id: int, head_hash: bytes, ts: int) -> dict[str, Any]:
        return {
            "headId": head_id,
            "headHash": "0x" + head_hash.hex(),
            "ts": ts,
            "signature": self.signer.sign_log_head(head_id, head_hash, ts),
        }

    async def publish_due(self, now: int | None = None) -> bool:
        now = int(time.time()) if now is None else now
        state = self.scanlog.publication_state()
        if not self.scanlog.verify_chain():
            raise RuntimeError("Cannot publish a scan log whose hash chain is invalid")

        published_id = int(state["last_published_id"])
        segments = list(state["segments"])
        current_head_id, current_head_hash = self.scanlog.head()
        has_new_entries = current_head_id > published_id
        unpublished_first = (
            self.scanlog.entries_after(published_id, limit=1)
            if has_new_entries
            else []
        )
        due_by_count = (
            current_head_id - published_id >= self.publish_every_n
        )
        due_by_age = bool(
            unpublished_first
            and now - unpublished_first[0].ts >= self.publish_every_s
        )
        republish = (
            state["index_cid"] is None
            or now - int(state["last_publish_ts"]) >= self._ttl_seconds()
        )
        if not (due_by_count or due_by_age or republish):
            return False

        if published_id:
            previous = self.scanlog.entry(published_id)
            if previous is None or bytes(previous.entry_hash) != bytes(state["head_hash"]):
                raise RuntimeError("Published scan-log head no longer matches the local log")
            previous_hash = bytes(previous.entry_hash)
        else:
            previous_hash = ZERO_HASH

        latest_segment_head: dict[str, Any] | None = None
        while has_new_entries and (due_by_count or due_by_age):
            entries = self.scanlog.entries_after(
                published_id,
                limit=min(self.publish_every_n, current_head_id - published_id),
            )
            if not entries:
                break
            segment_entries = []
            for entry in entries:
                expected_prev = previous_hash
                if bytes(entry.prev_hash) != expected_prev:
                    raise RuntimeError(f"Scan log has a broken link at entry {entry.id}")
                segment_entries.append(
                    {
                        "id": entry.id,
                        "leaf": "0x" + bytes(entry.leaf).hex(),
                        "entryHash": "0x" + bytes(entry.entry_hash).hex(),
                    }
                )
                previous_hash = bytes(entry.entry_hash)
            segment_head = self._signed_head(
                entries[-1].id,
                bytes(entries[-1].entry_hash),
                entries[-1].ts,
            )
            segment = {
                "version": 1,
                "fromId": entries[0].id,
                "toId": entries[-1].id,
                "prevHeadHash": "0x"
                + bytes(entries[0].prev_hash).hex(),
                "entries": segment_entries,
                "headId": segment_head["headId"],
                "headHash": segment_head["headHash"],
                "headTs": segment_head["ts"],
                "headSig": segment_head["signature"],
            }
            encoded = self._canonical_json(segment)
            if len(encoded) > MAX_OBJECT_SIZE:
                raise ValueError("A scan-log segment exceeds the IPFS single-chunk size limit")
            segments.append(await self.ipfs.put(encoded))
            published_id = entries[-1].id
            latest_segment_head = segment_head

            if published_id == current_head_id:
                break
            has_new_entries = current_head_id > published_id
            due_by_count = current_head_id - published_id >= self.publish_every_n
            remaining = self.scanlog.entries_after(published_id, limit=1)
            due_by_age = bool(
                remaining and now - remaining[0].ts >= self.publish_every_s
            )

        if latest_segment_head is None:
            if state["index_cid"] is not None:
                latest_segment_head = {
                    "headId": int(state["head_id"]),
                    "headHash": "0x" + bytes(state["head_hash"]).hex(),
                    "ts": int(state["head_ts"]),
                    "signature": str(state["head_signature"]),
                }
            else:
                latest_segment_head = self._signed_head(0, ZERO_HASH, 0)

        index = {
            "version": 1,
            "segments": segments,
            "headId": latest_segment_head["headId"],
            "headHash": latest_segment_head["headHash"],
            "headTs": latest_segment_head["ts"],
            "headSig": latest_segment_head["signature"],
        }
        index_cid = await self.ipfs.put(self._canonical_json(index))
        ipns_name = await self.ipfs.ensure_ipns_key(self.ipns_key_name)
        ipns_name = await self.ipfs.publish_ipns(
            index_cid,
            self.ipns_key_name,
            self.publish_lifetime,
            self.publish_ttl,
        )
        self.scanlog.save_publication_state(
            last_published_id=published_id,
            segments=segments,
            index_cid=index_cid,
            ipns_name=ipns_name,
            published_at=now,
            head_id=int(latest_segment_head["headId"]),
            head_hash=bytes.fromhex(
                str(latest_segment_head["headHash"]).removeprefix("0x")
            ),
            head_signature=str(latest_segment_head["signature"]),
            head_ts=int(latest_segment_head["ts"]),
            chain_id=int(self.signer.domain["chainId"]),
            contract_address=self.contract_address,
        )
        return True

    def _ttl_seconds(self) -> int:
        unit = self.publish_ttl[-1:].lower()
        try:
            amount = int(self.publish_ttl[:-1])
        except ValueError as exc:
            raise ValueError("IPNS_PUBLISH_TTL must be a duration such as 1h or 60m") from exc
        multipliers = {"s": 1, "m": 60, "h": 3600, "d": 86400}
        if amount <= 0 or unit not in multipliers:
            raise ValueError("IPNS_PUBLISH_TTL must be a positive duration")
        return amount * multipliers[unit]
