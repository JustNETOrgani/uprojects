from __future__ import annotations

import hashlib
from typing import Optional

from app.chain_client import ProductRecord
from app.ipfs_client import FetchResult, FetchStatus, digest32_to_cid


class FakeIPFS:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def put(self, data: bytes) -> str:
        cid = digest32_to_cid(hashlib.sha256(data).digest())
        self.objects[cid] = data
        return cid

    async def get(self, cid: str) -> Optional[bytes]:
        return self.objects.get(cid)

    async def fetch_verified(self, digest: bytes) -> FetchResult:
        obj = self.objects.get(digest32_to_cid(digest))
        if obj is None:
            return FetchResult(FetchStatus.UNAVAILABLE)
        if hashlib.sha256(obj).digest() != digest:
            return FetchResult(FetchStatus.MISMATCH)
        return FetchResult(FetchStatus.OK, obj, "fake")


class FakeChain:
    def __init__(
        self,
        chain_id: int = 31337,
        contract_address: str = "0x" + "12" * 20,
    ) -> None:
        self.chain_id = chain_id
        self.contract_address = contract_address
        self.records: dict[int, ProductRecord] = {}
        self.active_manufacturers: dict[str, bool] = {}
        self.batch_counts: dict[tuple[str, int], int] = {}
        self.metadata_counts: dict[bytes, int] = {}
        self.transaction_count = 0

    def next_product_id(self) -> int:
        return max(self.records, default=0) + 1

    def nonce(self, manufacturer: str) -> int:
        return 0

    def eip712_domain(self) -> dict[str, object]:
        return {
            "name": "AntiCounterfeit",
            "version": "1",
            "chainId": self.chain_id,
            "verifyingContract": self.contract_address,
        }

    def product_record(self, product_id: int) -> Optional[ProductRecord]:
        return self.records.get(product_id)

    def verification_record(self, product_id: int) -> Optional[ProductRecord]:
        return self.records.get(product_id)

    def is_active_manufacturer_at(self, manufacturer: str, block_number: int) -> bool:
        return self.active_manufacturers.get(manufacturer.lower(), False)

    def batch_count(self, manufacturer: str, batch_no: int) -> int:
        return self.batch_counts.get((manufacturer.lower(), batch_no), 0)

    def same_metadata_other_products(self, metadata_hash: bytes) -> int:
        return max(0, self.metadata_counts.get(metadata_hash, 1) - 1)

    def submit_registration(self, **kwargs):
        self.transaction_count += 1
        raise NotImplementedError("FakeChain registration is not used by verification")
