import hashlib
from dataclasses import replace

import pytest
from eth_account import Account
from eth_utils import keccak

from app.crypto import aead, binding
from app.crypto.eip712 import sign
from app.crypto.keys import LocalKeyWrapper, new_dek
from app.eval.fakes import FakeChain, FakeIPFS
from app.ipfs_client import digest32_to_cid, pack_object
from app.registration import canonical_json
from app.verification.pipeline import VerifyDependencies, verify as _verify
from app.verification.scoring import cs_points, decide
from app.verification.signals import p_date, p_pattern, p_state
from app.verification.timing import STAGES, StageTimings, TimedChain
from app.verification.types import Reason, Result
from app.chain_client import ProductRecord


PUBLIC = {
    "productName": "Example product",
    "category": "electronics",
    "batchNumber": "LOT-1",
    "manufacturingDate": 1_700_000_000,
}

def codes(pid, secret):
    return binding.encode_id_code(pid), binding.encode_secret_code(secret)


async def verify(qr=None, *args, **kwargs):
    """Accept an (identifier code, secret code) pair for full-mode calls."""
    if isinstance(qr, tuple):
        qr, kwargs["qr_secret"] = qr
    return await _verify(qr, *args, **kwargs)


NOW = 1_900_000_000
VERIFIER = "verifier-hash"
GEO = "u4pru"


class FixedScanLog:
    def __init__(self):
        self.active = set()
        self.history = {}
        self.entries = []

    def is_activated(self, product_id):
        return product_id in self.active

    def scans_for(self, product_id):
        return list(self.history.get(product_id, []))

    def append_scan(self, product_id, verifier, geo, timestamp):
        self.entries.append((product_id, verifier, geo, timestamp))
        self.history.setdefault(product_id, []).append((geo, timestamp))

    def activate_if_first(self, product_id, timestamp):
        if product_id in self.active:
            return False
        self.active.add(product_id)
        return True

    def append_registration_scan(self, product_id, registration_key, registered_at, verifier, geo, timestamp):
        scans = self.scans_for(product_id)
        self.append_scan(product_id, verifier, geo, timestamp)
        self.activate_if_first(product_id, timestamp)
        return None, scans


class UnchangedScanLog(FixedScanLog):
    def append_scan(self, product_id, verifier, geo, timestamp):
        return None

    def activate_if_first(self, product_id, timestamp):
        return False

    def append_registration_scan(self, product_id, registration_key, registered_at, verifier, geo, timestamp):
        return None, []


@pytest.fixture
def registered_product():
    manufacturer = Account.create()
    chain = FakeChain()
    ipfs = FakeIPFS()
    scanlog = FixedScanLog()
    public_bytes = canonical_json(PUBLIC)
    metadata_hash = keccak(public_bytes)
    secret = binding.new_secret()
    commit = binding.commitment(secret, 9)
    dek = new_dek()
    encrypted = aead.encrypt(
        dek,
        b"{}",
        aead.build_aad(9, manufacturer.address, chain.chain_id),
    )
    wrapped = LocalKeyWrapper(b"\x91" * 32).wrap(dek)
    packed = pack_object(public_bytes, encrypted, wrapped)
    cid = hashlib.sha256(packed).digest()

    batch_no = int.from_bytes(keccak(PUBLIC["batchNumber"].encode()), "big")
    domain = chain.eip712_domain()
    message = {
        "productId": 9,
        "ipfsDigest": cid,
        "metadataHash": metadata_hash,
        "commit": commit,
        "manufacturer": manufacturer.address,
        "batchNo": batch_no,
        "batchSize": 10,
        "nonce": 0,
        "deadline": NOW + 600,
    }
    signature = sign(manufacturer.key.hex(), domain, message)
    record = ProductRecord(
        manufacturer=manufacturer.address,
        ipfs_digest=cid,
        metadata_hash=metadata_hash,
        commit=commit,
        signature=signature,
        batch_no=batch_no,
        batch_size=10,
        nonce=0,
        deadline=NOW + 600,
        registered_at=1_800_000_000,
        block_number=55,
        state=0,
    )
    chain.records[9] = record
    chain.active_manufacturers[manufacturer.address.lower()] = True
    chain.batch_counts[(manufacturer.address.lower(), batch_no)] = 1
    chain.metadata_counts[metadata_hash] = 1
    # FakeIPFS uses CID values, whereas the on-chain field contains sha2-256.
    ipfs.objects = {digest32_to_cid(cid): packed}
    return {
        "manufacturer": manufacturer,
        "chain": chain,
        "ipfs": ipfs,
        "scanlog": scanlog,
        "secret": secret,
        "record": record,
        "message": message,
    }


def dependencies(product, scanlog=None):
    return VerifyDependencies(
        chain=product["chain"],
        ipfs=product["ipfs"],
        scanlog=scanlog or product["scanlog"],
    )


@pytest.mark.asyncio
async def test_valid_product_verifies_without_sending_a_transaction(registered_product):
    product = registered_product
    outcome = await verify(
        codes(9, product["secret"]),
        VERIFIER,
        GEO,
        NOW,
        dependencies(product),
    )

    assert outcome.result is Result.AUTHENTIC
    assert outcome.score == 1.0
    assert outcome.reasons == ()
    assert product["chain"].transaction_count == 0
    assert len(product["scanlog"].entries) == 1


@pytest.mark.asyncio
async def test_optional_stage_timings_cover_the_verification_pipeline(registered_product):
    product = registered_product
    timings = StageTimings()
    deps = replace(
        dependencies(product),
        chain=TimedChain(product["chain"], timings),
        stage_recorder=timings,
    )
    outcome = await verify(
        codes(9, product["secret"]), VERIFIER, GEO, NOW, deps
    )

    assert outcome.result is Result.AUTHENTIC
    assert set(timings.as_dict()) == set(STAGES)
    assert timings.total("chain_call") > 0
    assert timings.total("ipfs_get") > 0
    assert timings.total("scan_log_write") >= 0


def test_api_stage_timings_are_opt_in_and_return_all_stages(
    registered_product, monkeypatch
):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.v1.endpoints import verification as verification_endpoint
    from app.core.config import settings

    product = registered_product
    deps = dependencies(product)

    async def get_dependencies():
        return deps

    monkeypatch.setattr(
        verification_endpoint, "_get_dependencies", get_dependencies
    )
    monkeypatch.setattr(settings, "BENCHMARK_STAGE_TIMINGS", False)
    monkeypatch.setattr(settings, "APP_ENV", "development")
    app = FastAPI()
    app.include_router(verification_endpoint.router)
    payload = {
        "qr_id": binding.encode_id_code(9),
        "qr_secret": binding.encode_secret_code(product["secret"]),
        "verifier": VERIFIER,
        "lat": 37.7749,
        "lon": -122.4194,
    }

    with TestClient(app) as client:
        disabled = client.post(
            "/verify",
            json=payload,
            headers={"x-benchmark-stage-timings": "1"},
        )
        assert disabled.status_code == 403

        monkeypatch.setattr(settings, "BENCHMARK_STAGE_TIMINGS", True)
        monkeypatch.setattr(settings, "APP_ENV", "production")
        production = client.post(
            "/verify",
            json=payload,
            headers={"x-benchmark-stage-timings": "1"},
        )
        assert production.status_code == 403

        monkeypatch.setattr(settings, "APP_ENV", "development")
        measured = client.post(
            "/verify",
            json=payload,
            headers={"x-benchmark-stage-timings": "1"},
        )
        ordinary = client.post("/verify", json=payload)

    assert measured.status_code == ordinary.status_code == 200
    assert set(measured.json()["stageTimingsMs"]) == set(STAGES)
    assert set(measured.json()["stageTimingCounts"]) == set(STAGES)
    assert "stageTimingsMs" not in ordinary.json()
    assert "stageTimingCounts" not in ordinary.json()


@pytest.mark.asyncio
async def test_verification_uses_the_dedicated_read_only_chain_call(registered_product, monkeypatch):
    product = registered_product
    requested = []
    original = product["chain"].verification_record
    def verification_record(product_id):
        requested.append(product_id)
        return original(product_id)
    monkeypatch.setattr(product["chain"], "verification_record", verification_record)
    outcome = await verify(
        codes(9, product["secret"]),
        VERIFIER, GEO, NOW, dependencies(product),
    )
    assert requested == [9]
    assert outcome.result is Result.AUTHENTIC
    assert product["chain"].transaction_count == 0


@pytest.mark.asyncio
async def test_reused_product_id_does_not_inherit_prior_registration_scans(registered_product, tmp_path):
    from app.scanlog import SQLiteScanLog

    product = registered_product
    log = SQLiteScanLog(tmp_path / "scans.sqlite3", hash_salt="test-salt")
    log.append_scan(9, "old", GEO, product["record"].registered_at - 1)
    log.activate_if_first(9, product["record"].registered_at - 1)
    qr = codes(9, product["secret"])
    first = await verify(qr, VERIFIER, GEO, NOW, dependencies(product, log))
    second = await verify(qr, VERIFIER, GEO, NOW + 1, dependencies(product, log))
    assert first.result is Result.AUTHENTIC
    assert Reason.ALREADY_ACTIVATED not in first.reasons
    assert Reason.ALREADY_ACTIVATED in second.reasons
    assert log.verify_chain()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("qr", "expected"),
    [
        ("not-a-qr", Reason.QR_INVALID),
        (codes(999, b"\x01" * 16), Reason.NOT_ON_CHAIN),
    ],
)
async def test_qr_and_chain_hard_gates(qr, expected, registered_product):
    outcome = await verify(qr, VERIFIER, GEO, NOW, dependencies(registered_product))
    assert outcome.result is Result.COUNTERFEIT
    assert outcome.score == 0.0
    assert outcome.reasons == (expected,)


@pytest.mark.asyncio
async def test_ipfs_tampering_is_a_hard_gate(registered_product):
    product = registered_product
    cid = next(iter(product["ipfs"].objects))
    product["ipfs"].objects[cid] += b"tampered"

    outcome = await verify(
        codes(9, product["secret"]),
        VERIFIER,
        GEO,
        NOW,
        dependencies(product),
    )

    assert outcome.result is Result.COUNTERFEIT
    assert outcome.score == 0.0
    assert outcome.reasons == (Reason.IPFS_MISMATCH,)


@pytest.mark.asyncio
async def test_storage_outage_is_inconclusive_without_recording_scan(registered_product):
    product = registered_product
    product["ipfs"].objects.clear()
    outcome = await verify(
        codes(9, product["secret"]),
        VERIFIER,
        GEO,
        NOW,
        dependencies(product),
    )
    assert outcome.result is Result.INCONCLUSIVE
    assert outcome.score is None
    assert outcome.reasons == (Reason.STORAGE_UNAVAILABLE,)
    assert outcome.receipt is None
    assert product["scanlog"].entries == []
    assert product["scanlog"].active == set()


@pytest.mark.asyncio
async def test_storage_outage_api_response_contains_retry_delay(registered_product, monkeypatch):
    from app.api.v1.endpoints import verification

    product = registered_product
    product["ipfs"].objects.clear()
    monkeypatch.setattr(verification, "_dependencies", dependencies(product))
    response = await verification.verify_product(
        verification.VerifyRequest(
            qr_id=codes(9, product["secret"])[0],
            qr_secret=codes(9, product["secret"])[1],
            verifier=VERIFIER,
            lat=0,
            lon=0,
        )
    )
    assert response["result"] == "Inconclusive"
    assert response["score"] is None
    assert response["receipt"] is None
    assert response["reasons"] == ["STORAGE_UNAVAILABLE"]
    assert response["retryAfterSeconds"] > 0
    assert product["scanlog"].entries == []


@pytest.mark.asyncio
async def test_old_contract_reports_unavailable_without_recording_scan(registered_product, monkeypatch):
    from fastapi import HTTPException
    from app.api.v1.endpoints import verification
    from app.chain_client import VerificationContractUnavailableError

    product = registered_product
    def unsupported(_):
        raise VerificationContractUnavailableError("Updated contract required")
    monkeypatch.setattr(product["chain"], "verification_record", unsupported)
    monkeypatch.setattr(verification, "_dependencies", dependencies(product))
    with pytest.raises(HTTPException) as exc_info:
        await verification.verify_product(
            verification.VerifyRequest(
                qr_id=codes(9, product["secret"])[0],
                qr_secret=codes(9, product["secret"])[1],
                verifier=VERIFIER, lat=0, lon=0,
            )
        )
    assert exc_info.value.status_code == 503
    assert product["scanlog"].entries == []


@pytest.mark.asyncio
async def test_metadata_mismatch_is_a_hard_gate(registered_product):
    product = registered_product
    record = product["record"]
    product["chain"].records[9] = ProductRecord(
        **{**record.__dict__, "metadata_hash": b"\x00" * 32}
    )

    outcome = await verify(
        codes(9, product["secret"]),
        VERIFIER,
        GEO,
        NOW,
        dependencies(product),
    )
    assert outcome.reasons == (Reason.METADATA_MISMATCH,)
    assert outcome.score == 0.0


@pytest.mark.asyncio
async def test_invalid_signature_and_wrong_secret_are_hard_gates(registered_product):
    product = registered_product
    record = product["record"]
    attacker = Account.create()
    product["chain"].records[9] = ProductRecord(
        **{
            **record.__dict__,
            "signature": sign(
                attacker.key.hex(), product["chain"].eip712_domain(), product["message"]
            ),
        }
    )
    signer_failure = await verify(
        codes(9, product["secret"]),
        VERIFIER,
        GEO,
        NOW,
        dependencies(product),
    )
    assert signer_failure.reasons == (Reason.SIGNER_INVALID,)

    product["chain"].records[9] = record
    secret_failure = await verify(
        codes(9, b"\x88" * 16),
        VERIFIER,
        GEO,
        NOW,
        dependencies(product),
    )
    assert secret_failure.reasons == (Reason.SECRET_MISMATCH,)


def test_pattern_and_date_boundaries():
    assert p_pattern([("a", NOW)], "a", NOW, theta=2, window=60, burst=5) == 0
    assert p_pattern([("a", NOW)], "b", NOW, theta=2, window=60, burst=5) == 20
    assert p_pattern([], "a", NOW, theta=2, window=60, burst=5) == 0
    assert p_pattern(
        [("a", NOW), ("b", NOW)], "c", NOW, theta=2, window=60, burst=5
    ) == 50
    assert p_pattern(
        [("a", NOW - 60), ("a", NOW - 59)], "a", NOW, window=60, burst=1
    ) == 30
    # The current scan is the burst-th scan: 4 earlier + this one is not a burst.
    assert p_pattern([("a", NOW)] * 4, "a", NOW, window=60, burst=5) == 0
    assert p_pattern([("a", NOW)] * 5, "a", NOW, window=60, burst=5) == 30


@pytest.mark.asyncio
async def test_record_only_mode_is_read_only_and_never_authentic(registered_product):
    product = registered_product
    deps = dependencies(product)
    outcome = await verify("PA1:9", "retailer", "", NOW, deps, mode="record-only")
    assert outcome.result is Result.RECORD_VALID
    assert outcome.score == 1.0
    assert outcome.receipt is None
    assert product["scanlog"].entries == [] and product["scanlog"].active == set()

    # A wrong secret is irrelevant here, and a later full scan is still the first one.
    combined = await verify(
        codes(9, b"\x77" * 16), "retailer", "", NOW, deps, mode="record-only"
    )
    assert combined.result is Result.RECORD_VALID
    first = await verify(
        codes(9, product["secret"]), VERIFIER, GEO, NOW, deps
    )
    assert first.result is Result.AUTHENTIC


@pytest.mark.asyncio
async def test_record_only_mode_counts_only_under_review_and_checks_the_record(registered_product):
    product = registered_product
    product["chain"].records[9] = replace(product["record"], state=2)
    flagged = await verify("PA1:9", "retailer", "", NOW, dependencies(product), mode="record-only")
    assert flagged.result is Result.SUSPICIOUS and flagged.reasons == (Reason.UNDER_REVIEW,)
    unknown = await verify("PA1:10", "retailer", "", NOW, dependencies(product), mode="record-only")
    assert unknown.reasons == (Reason.NOT_ON_CHAIN,)
    malformed = await verify("PS1:00", "retailer", "", NOW, dependencies(product), mode="record-only")
    assert malformed.reasons == (Reason.QR_INVALID,)
    # Full mode still needs the secret code.
    no_secret = await verify("PA1:9", VERIFIER, GEO, NOW, dependencies(product))
    assert no_secret.reasons == (Reason.QR_INVALID,)


@pytest.mark.asyncio
async def test_current_scan_counts_in_the_pattern_penalty(registered_product):
    product = registered_product
    qr = codes(9, product["secret"])
    deps = dependencies(product)
    await verify(qr, VERIFIER, GEO, NOW, deps)
    second = await verify(qr, VERIFIER, "u4pru"[:4] + "x", NOW + 1, deps)
    assert Reason.MULTI_LOCATION in second.reasons
    assert second.signals["pattern"] == 20


def test_simultaneous_first_scans_produce_one_authentic(registered_product, tmp_path):
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from app.scanlog import SQLiteScanLog

    product = registered_product
    log = SQLiteScanLog(tmp_path / "scans.sqlite3", hash_salt="test-salt")
    deps = dependencies(product, log)
    qr = codes(9, product["secret"])
    with ThreadPoolExecutor(max_workers=16) as pool:
        outcomes = list(pool.map(
            lambda _: asyncio.run(verify(qr, VERIFIER, GEO, NOW, deps)), range(32)
        ))
    assert [o.result for o in outcomes].count(Result.AUTHENTIC) == 1
    assert all(
        Reason.ALREADY_ACTIVATED in o.reasons
        for o in outcomes if o.result is not Result.AUTHENTIC
    )
    assert log.verify_chain()


    assert p_date(201, 200, NOW, min_age=60) == 50
    assert p_date(100, NOW - 30, NOW, min_age=60) == 20
    assert p_date(100, NOW - 100, NOW, min_age=60) == 0
    assert p_state(2, False) == 50
    assert p_state(0, True) == 30


def test_fixed_penalty_design_properties_exhaustively():
    from itertools import product

    penalties = product(
        (0, 50),
        (0, 20, 30, 50),
        (0, 20, 50),
        (0, 30, 50),
    )
    combinations = list(penalties)
    assert len(combinations) == 72

    for duplicate, pattern, date, state in combinations:
        values = (duplicate, pattern, date, state)
        points = cs_points(
            {
                "dup": duplicate,
                "pattern": pattern,
                "date": date,
                "state": state,
            }
        )
        result = decide(points)
        for penalty in values:
            if penalty:
                assert decide(cs_points({"single": penalty})) is not Result.COUNTERFEIT
        if 50 in values:
            assert result is not Result.AUTHENTIC
        if sum(value > 0 for value in values) >= 2:
            assert result is not Result.AUTHENTIC
        for index, value in enumerate(values):
            if value == 50 and any(other > 0 for i, other in enumerate(values) if i != index):
                assert result is Result.COUNTERFEIT


@pytest.mark.asyncio
async def test_pipeline_is_deterministic_and_never_uses_chain_transactions(
    registered_product,
):
    product = registered_product
    deps = dependencies(product, UnchangedScanLog())
    qr = codes(9, product["secret"])
    outcomes = [
        await verify(qr, VERIFIER, GEO, NOW, deps)
        for _ in range(1000)
    ]

    assert all(outcome == outcomes[0] for outcome in outcomes)
    assert product["chain"].transaction_count == 0
