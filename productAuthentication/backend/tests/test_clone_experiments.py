import asyncio
from dataclasses import replace

import pytest
from eth_utils import keccak

from app.eval.clone_experiments import (
    MemoryScanLog,
    _label_swap_sample,
    _scan_sequence,
    _verify,
)
from app.eval.dataset import generate
from app.verification.types import Reason, Result


@pytest.fixture
def products():
    samples = generate(24, 52, 17)
    return [sample for sample in samples if sample.group == "G1"][:2]


@pytest.mark.asyncio
async def test_clone_first_is_accepted_and_genuine_later_is_flagged(products):
    product = products[0]
    outcomes = await _scan_sequence(
        product,
        [("clone", "u4prv"), ("genuine", "u4pru")],
    )

    assert outcomes[0][1].result is Result.AUTHENTIC
    assert outcomes[1][1].result is Result.SUSPICIOUS
    assert Reason.ALREADY_ACTIVATED in outcomes[1][1].reasons


@pytest.mark.asyncio
async def test_label_swap_fails_binding_check(products):
    sample_a, sample_b = products
    swapped = _label_swap_sample(sample_a, sample_b, 17)
    outcome = await _verify(swapped, MemoryScanLog())

    assert outcome.result is Result.COUNTERFEIT
    assert (
        Reason.SECRET_MISMATCH in outcome.reasons
        or Reason.METADATA_MISMATCH in outcome.reasons
    )


@pytest.mark.asyncio
async def test_record_only_scan_does_not_activate_product(products):
    product = products[0]
    log = MemoryScanLog()
    record_only = replace(product, mode="record-only", qr_secret=None)

    retailer = await _verify(record_only, log)
    assert log.entries == 0
    first_full = await _verify(product, log)

    assert retailer.result is Result.RECORD_VALID
    assert log.entries == 1
    assert first_full.result is Result.AUTHENTIC

