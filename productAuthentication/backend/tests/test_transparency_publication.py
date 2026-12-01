import hashlib
import json
from types import SimpleNamespace

import pytest
from eth_account import Account
from eth_utils import keccak
from pydantic import ValidationError

from app.audit import prove_equivocation, prove_omission
from app.logpub import LogPublisher
from app.monitor import monitor_once, verify_publication
from app.receipts import ReceiptSigner
from app.api.v1.api import api_router
from app.schemas.product import Product as ProductSchema, ProductUpdate
from app.scanlog import ScanEntry, SQLiteScanLog
from app.services.product_storage_service import product_to_document


class MemoryIPFS:
    def __init__(self):
        self.objects = {}
        self.ipns = {}

    async def put(self, data: bytes) -> str:
        cid = "cid-" + hashlib.sha256(data).hexdigest()
        self.objects[cid] = data
        return cid

    async def get(self, cid: str) -> bytes | None:
        return self.objects.get(cid)

    async def ensure_ipns_key(self, name: str) -> str:
        return "ipns-" + name

    async def publish_ipns(self, cid: str, key_name: str, lifetime: str, ttl: str) -> str:
        self.ipns["ipns-" + key_name] = cid
        return "ipns-" + key_name

    async def resolve_ipns(self, name: str) -> str:
        return self.ipns[name]


def test_legacy_routes_are_removed_and_product_api_hides_confidential_fields():
    route_methods = {
        route.path: route.methods or set()
        for route in api_router.routes
    }
    assert "/verify" in route_methods
    assert "/log/head" in route_methods
    assert "/register/prepare" in route_methods
    assert "/register/submit" in route_methods
    assert not any(path.startswith("/verifications") for path in route_methods)
    assert not any(
        "POST" in methods and path.rstrip("/") == "/products"
        for path, methods in route_methods.items()
    )
    assert not any(path.endswith("/verify-product") for path in route_methods)
    assert not any(path.endswith("/registration-transaction") for path in route_methods)
    assert not any(path.endswith("/registration-confirmation") for path in route_methods)
    assert "product_description" not in ProductSchema.model_fields
    with pytest.raises(ValidationError):
        ProductUpdate(product_description="confidential text")
    public_document = product_to_document(
        SimpleNamespace(
            id=1,
            blockchain_id=1,
            product_name="Public name",
            product_description="confidential text",
            manufacturing_date=None,
            batch_number="batch",
            category="electronics",
            qr_code_hash="hash",
            qr_code_path=None,
            is_active=True,
            created_at=None,
            updated_at=None,
        )
    )
    assert "product_description" not in public_document
    assert "confidential text" not in json.dumps(public_document)


def _publisher(log, ipfs, signer, *, publish_every_n=100):
    return LogPublisher(
        scanlog=log,
        ipfs=ipfs,
        signer=signer,
        contract_address=signer.domain["verifyingContract"],
        publish_every_n=publish_every_n,
        publish_every_s=300,
    )


@pytest.mark.asyncio
async def test_publication_is_hash_only_extends_and_is_idempotent(tmp_path):
    signer = ReceiptSigner(
        Account.create().key.hex(), 31337, "0x" + "12" * 20
    )
    log = SQLiteScanLog(tmp_path / "scans.sqlite3", hash_salt="test-salt")
    ipfs = MemoryIPFS()
    publisher = _publisher(log, ipfs, signer, publish_every_n=2)
    log.append_scan(7, "private-verifier@example.test", "u4pru", 100)
    log.append_scan(8, "private-verifier@example.test", "u4prv", 101)

    assert await publisher.publish_due(now=101)
    first_state = log.publication_state()
    first_index = json.loads(ipfs.objects[first_state["index_cid"]])
    first_segments = [json.loads(ipfs.objects[cid]) for cid in first_index["segments"]]
    assert verify_publication(first_index, first_segments, signer.address)
    assert b"private-verifier" not in b"".join(ipfs.objects.values())
    assert all(
        set(entry) == {"id", "leaf", "entryHash"}
        for segment in first_segments
        for entry in segment["entries"]
    )
    assert not await publisher.publish_due(now=102)

    log.append_scan(9, "private-verifier@example.test", "u4prw", 102)
    assert await publisher.publish_due(now=402)
    second_state = log.publication_state()
    second_index = json.loads(ipfs.objects[second_state["index_cid"]])
    second_segments = [json.loads(ipfs.objects[cid]) for cid in second_index["segments"]]
    assert len(second_segments) == 2
    assert verify_publication(second_index, second_segments, signer.address)


@pytest.mark.asyncio
async def test_monitor_accepts_extension_and_records_fork_evidence(tmp_path):
    signer = ReceiptSigner(
        Account.create().key.hex(), 31337, "0x" + "34" * 20
    )
    ipfs = MemoryIPFS()
    first_log = SQLiteScanLog(tmp_path / "first.sqlite3", hash_salt="first-salt")
    first_publisher = _publisher(first_log, ipfs, signer, publish_every_n=2)
    first_log.append_scan(1, "v1", "u4pru", 100)
    first_log.append_scan(2, "v1", "u4prv", 101)
    await first_publisher.publish_due(now=101)

    state_path = tmp_path / "monitor_state.json"
    evidence_dir = tmp_path / "evidence"
    assert await monitor_once(
        operator_address=signer.address,
        ipfs=ipfs,
        ipns_name="ipns-scanlog",
        state_path=state_path,
        evidence_dir=evidence_dir,
    ) == 0

    first_log.append_scan(3, "v1", "u4prw", 102)
    await first_publisher.publish_due(now=402)
    assert await monitor_once(
        operator_address=signer.address,
        ipfs=ipfs,
        ipns_name="ipns-scanlog",
        state_path=state_path,
        evidence_dir=evidence_dir,
    ) == 0

    competing_log = SQLiteScanLog(tmp_path / "competing.sqlite3", hash_salt="other-salt")
    competing_publisher = _publisher(competing_log, ipfs, signer, publish_every_n=2)
    competing_log.append_scan(1, "other-verifier", "u4pru", 100)
    competing_log.append_scan(2, "other-verifier", "u4prv", 101)
    await competing_publisher.publish_due(now=101)
    assert await monitor_once(
        operator_address=signer.address,
        ipfs=ipfs,
        ipns_name="ipns-scanlog",
        state_path=state_path,
        evidence_dir=evidence_dir,
    ) == 1
    assert (evidence_dir / "fork_2.json").is_file()


def test_audit_proves_omission_and_signed_equivocation():
    signer = ReceiptSigner(
        Account.create().key.hex(), 31337, "0x" + "56" * 20
    )
    entry = ScanEntry(
        id=1,
        pid=41,
        verifier_hash=b"\x01" * 32,
        geo="u4pru",
        ts=100,
        leaf=b"\x02" * 32,
        prev_hash=b"\x00" * 32,
        entry_hash=b"\x03" * 32,
    )
    receipt = signer.issue_receipt(entry, (1, entry.entry_hash), True)
    published_head_hash = keccak(b"published head")
    published_index = {
        "headId": 2,
        "headHash": "0x" + published_head_hash.hex(),
        "headTs": 200,
        "headSig": signer.sign_log_head(2, published_head_hash, 200),
    }
    replaced_segment = {
        "entries": [{"id": 1, "entryHash": "0x" + (b"\x04" * 32).hex()}]
    }
    assert prove_omission(
        receipt,
        published_index,
        [replaced_segment],
        signer.address,
        signer.domain,
    ) is not None
    assert prove_omission(
        receipt,
        published_index,
        [{"entries": [{"id": 1, "entryHash": receipt["entryHash"]}]}],
        signer.address,
        signer.domain,
    ) is None

    second_entry = ScanEntry(
        id=2,
        pid=41,
        verifier_hash=b"\x05" * 32,
        geo="u4prv",
        ts=101,
        leaf=b"\x06" * 32,
        prev_hash=entry.entry_hash,
        entry_hash=b"\x07" * 32,
    )
    second_receipt = signer.issue_receipt(
        second_entry, (2, second_entry.entry_hash), True
    )
    assert prove_equivocation(
        receipt,
        second_receipt,
        signer.address,
        signer.domain,
    ) is not None
