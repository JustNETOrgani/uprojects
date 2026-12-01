import json
import hashlib
import os
from collections import Counter

import pytest

from app.crypto.aead import build_aad, decrypt
from app.crypto.keys import LocalKeyWrapper
from app.eval.dataset import CHAIN_ID, Sample, generate, object_bytes, write_jsonl
from app.eval.metrics import calculate_metrics
from app.eval.registration_cases import IsolatedHardhat, run_registration_cases
from app.eval.run_dataset import evaluate_sample
from app.ipfs_client import parse_object


@pytest.mark.asyncio
async def test_seeded_dataset_round_trip_and_group_behavior(tmp_path):
    samples = generate(6, 13, 17)
    assert samples == generate(6, 13, 17)
    assert samples != generate(6, 13, 18)
    assert Counter(s.group for s in samples)["A10"] == 3
    path = tmp_path / "cases.jsonl"
    write_jsonl(samples, path)
    restored = [Sample(**json.loads(line)) for line in path.read_text().splitlines()]
    sample = restored[0]
    obj = object_bytes(sample.public_json, sample.product_id, sample.record["manufacturer"])
    _, encrypted, wrapped = parse_object(obj)
    key = LocalKeyWrapper(hashlib.sha256(b"synthetic-evaluation-wrapping-key").digest()).unwrap(wrapped)
    assert decrypt(key, encrypted, build_aad(sample.product_id, sample.record["manufacturer"], CHAIN_ID)) == b"{}"
    results = [await evaluate_sample(sample) for sample in restored]
    grouped = {result["group"]: result for result in results}
    for group, result, reason in [
        ("A1", "Counterfeit", "QR_INVALID"),
        ("A2", "Counterfeit", "NOT_ON_CHAIN"),
        ("A3", "Counterfeit", "SECRET_MISMATCH"),
        ("A4", "Counterfeit", "IPFS_MISMATCH"),
        ("A5", "Counterfeit", "METADATA_MISMATCH"),
        ("A6p", "Counterfeit", "SIGNER_INVALID"),
        ("A7b", "Suspicious", "UNDER_REVIEW"),
        ("A8a", "Suspicious", "DUPLICATE_BATCH"),
        ("A11", "Suspicious", "SCAN_BURST"),
        ("A12", "Suspicious", "ALREADY_ACTIVATED"),
    ]:
        assert grouped[group]["result"] == result
        assert reason in grouped[group]["reasons"]
    assert grouped["G1"]["result"] == "Authentic"
    assert grouped["G2"]["result"] == "Suspicious"
    assert calculate_metrics(results)["genuine"] == 6
    assert calculate_metrics(results)["counterfeit"] == 13


def test_generator_rejects_nonrepresentable_counts():
    with pytest.raises(ValueError):
        generate(7, 13, 1)
    with pytest.raises(ValueError):
        generate(6, 12, 1)


@pytest.mark.skipif(
    os.environ.get("RUN_ISOLATED_HARDHAT_TEST") != "1",
    reason="Set RUN_ISOLATED_HARDHAT_TEST=1 to run isolated Hardhat integration",
)
def test_registration_attack_variants_revert_on_real_contract():
    variants = {
        "A6": ("unregistered", "wrong_key"),
        "A7a": ("suspended", "revoked"),
        "A8b": ("existing_id", "skipped_id"),
        "A9": ("replay", "expired", "wrong_chain", "wrong_contract"),
    }
    samples = [
        Sample(sample_id=case, group=group, attack_class=group, label=None,
               mode="registration", registration_case=case)
        for group, cases in variants.items() for case in cases
    ]
    with IsolatedHardhat() as web3:
        results = run_registration_cases(web3, samples, 17)
    assert len(results) == 10
    assert all(result["reverted"] for result in results)
