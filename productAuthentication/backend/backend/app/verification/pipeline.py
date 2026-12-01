from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, TypeVar
from eth_utils import keccak, to_canonical_address

from app.core.config import PARAMS, PUBLIC_FIELDS, TAU_HI, TAU_LO
from app.verification.timing import StageTimings

from .gates import (
    VerificationContext,
    g_chain,
    g_consistency,
    g_ipfs,
    g_qr,
    g_secret,
    g_signer,
)
from .scoring import cs_points, decide
from .signals import (
    manufacturing_timestamp,
    p_date,
    p_dup,
    p_pattern,
    p_state,
)
from .types import Reason, Result, VerifyOutcome

T = TypeVar("T")


@dataclass(frozen=True)
class VerificationConfig:
    theta: int = PARAMS["theta"]
    window: int = PARAMS["window"]
    burst: int = PARAMS["burst"]
    min_age: int = PARAMS["min_age"]
    tau_lo: int = TAU_LO
    tau_hi: int = TAU_HI
    disabled: frozenset[str] = field(default_factory=frozenset)


@dataclass
class VerifyDependencies:
    chain: Any
    ipfs: Any
    scanlog: Any
    cfg: VerificationConfig = field(default_factory=VerificationConfig)
    receipts: Any = None
    stage_recorder: StageTimings | None = None


def _timed_stage(
    deps: VerifyDependencies,
    stage: str,
    operation: Callable[[], T],
    *,
    exclude_chain_calls: bool = False,
) -> T:
    recorder = deps.stage_recorder
    if recorder is None:
        return operation()

    started = perf_counter()
    chain_before = recorder.total("chain_call")
    try:
        return operation()
    finally:
        elapsed = (perf_counter() - started) * 1000
        if exclude_chain_calls:
            elapsed -= recorder.total("chain_call") - chain_before
        recorder.record(stage, max(0.0, elapsed))


async def _timed_async_stage(
    deps: VerifyDependencies,
    stage: str,
    operation: Callable[[], Awaitable[T]],
) -> T:
    recorder = deps.stage_recorder
    if recorder is None:
        return await operation()

    started = perf_counter()
    try:
        return await operation()
    finally:
        recorder.record(stage, (perf_counter() - started) * 1000)


async def verify(
    qr: str,
    verifier: str,
    geo: str,
    now: int,
    deps: VerifyDependencies,
    mode: str = "full",
    qr_secret: str | None = None,
) -> VerifyOutcome:
    """`qr` is the visible identifier code; `qr_secret` is required in full mode."""
    if mode not in ("full", "record-only"):
        raise ValueError("mode must be 'full' or 'record-only'")
    record_only = mode == "record-only"
    ctx = VerificationContext(
        qr=qr, chain=deps.chain, ipfs=deps.ipfs, mode=mode, qr_secret=qr_secret
    )
    gates = (
        ("qr", g_qr),
        ("chain", g_chain),
        ("ipfs", g_ipfs),
        ("consistency", g_consistency),
        ("signer", g_signer),
        ("secret", g_secret),
    )
    for layer, gate in gates:
        if layer == "qr":
            reason = _timed_stage(deps, "qr_decode", lambda: g_qr(ctx))
        elif layer == "chain":
            reason = g_chain(ctx)
        elif layer == "ipfs":
            reason = await _timed_async_stage(
                deps, "ipfs_get", lambda: g_ipfs(ctx)
            )
        elif layer == "consistency":
            reason = _timed_stage(
                deps,
                "hash_signature_checks",
                lambda: g_consistency(
                    ctx, skip_hash_check=layer in deps.cfg.disabled
                ),
                exclude_chain_calls=True,
            )
        elif layer == "signer":
            reason = _timed_stage(
                deps,
                "hash_signature_checks",
                lambda: g_signer(ctx),
                exclude_chain_calls=True,
            )
        elif layer == "secret":
            reason = _timed_stage(
                deps,
                "hash_signature_checks",
                lambda: g_secret(ctx),
                exclude_chain_calls=True,
            )
        else:
            reason = gate(ctx)
        if reason is not None and layer not in deps.cfg.disabled:
            if reason == Reason.STORAGE_UNAVAILABLE:
                return VerifyOutcome(Result.INCONCLUSIVE, None, (reason,))
            return VerifyOutcome(Result.COUNTERFEIT, 0.0, (reason,))

    assert ctx.pid is not None
    assert ctx.record is not None
    assert ctx.public_fields is not None
    product_id = ctx.pid
    record = ctx.record
    scoring_started = perf_counter() if deps.stage_recorder else None
    chain_before_scoring = (
        deps.stage_recorder.total("chain_call") if deps.stage_recorder else 0.0
    )
    duplicate_penalty = 0
    if "dup" not in deps.cfg.disabled:
        duplicate_penalty = p_dup(
            deps.chain.batch_count(record.manufacturer, record.batch_no),
            record.batch_size,
            deps.chain.same_metadata_other_products(record.metadata_hash),
        )

    date_penalty = 0
    if "date" not in deps.cfg.disabled:
        manufacturing_date = manufacturing_timestamp(
            ctx.public_fields["manufacturingDate"]
        )
        date_penalty = p_date(
            manufacturing_date,
            record.registered_at,
            now,
            min_age=deps.cfg.min_age,
        )

    public_fields = {
        key: ctx.public_fields[key]
        for key in PUBLIC_FIELDS
        if key in ctx.public_fields
    }
    manufacturing_date = manufacturing_timestamp(
        ctx.public_fields["manufacturingDate"]
    )

    if record_only:
        # Retailer check: nothing is activated, logged or receipted. Only an
        # on-chain UnderReview state counts; a copied identifier code passes.
        state_penalty = (
            p_state(record.state, False) if "state" not in deps.cfg.disabled else 0
        )
        penalties = {
            "dup": duplicate_penalty,
            "pattern": 0,
            "date": date_penalty,
            "state": state_penalty,
        }
        points = cs_points(penalties)
        outcome = VerifyOutcome(
            result=decide(
                points, deps.cfg.tau_lo, deps.cfg.tau_hi, full=False
            ),
            score=points / 100,
            reasons=tuple(
                _soft_reasons(
                    duplicate_penalty, 0, [], geo, deps.cfg, date_penalty,
                    manufacturing_date, record.registered_at,
                    state_penalty, record.state, False, now,
                )
            ),
            signals=penalties,
            receipt=None,
            public_fields=public_fields,
        )
        _record_scoring_time(deps, scoring_started, chain_before_scoring)
        return outcome

    registration_key = keccak(
        int(deps.chain.chain_id).to_bytes(32, "big")
        + to_canonical_address(deps.chain.contract_address)
        + product_id.to_bytes(32, "big")
        + record.commit
    )
    # The scan is appended and the earlier scans of this registration are read
    # in one write transaction, so exactly one full-mode scan finds none
    # (is_first) even under concurrency.
    entry, scans = _timed_stage(
        deps,
        "scan_log_write",
        lambda: deps.scanlog.append_registration_scan(
            product_id, registration_key, record.registered_at,
            verifier, geo, now,
        ),
    )
    activated = bool(scans)
    pattern_penalty = 0
    if "pattern" not in deps.cfg.disabled:
        pattern_penalty = p_pattern(
            scans,
            geo,
            now,
            theta=deps.cfg.theta,
            window=deps.cfg.window,
            burst=deps.cfg.burst,
        )

    state_penalty = 0
    if "state" not in deps.cfg.disabled:
        state_penalty = p_state(record.state, activated)

    penalties = {
        "dup": duplicate_penalty,
        "pattern": pattern_penalty,
        "date": date_penalty,
        "state": state_penalty,
    }
    points = cs_points(penalties)
    result = decide(points, deps.cfg.tau_lo, deps.cfg.tau_hi)
    reasons = _soft_reasons(
        duplicate_penalty,
        pattern_penalty,
        scans,
        geo,
        deps.cfg,
        date_penalty,
        manufacturing_date,
        record.registered_at,
        state_penalty,
        record.state,
        activated,
        now,
    )
    _record_scoring_time(deps, scoring_started, chain_before_scoring)

    is_first = not activated
    receipt = None
    if deps.receipts is not None:
        receipt = _timed_stage(
            deps,
            "hash_signature_checks",
            lambda: deps.receipts.issue_receipt(
                entry, deps.scanlog.head(), is_first
            ),
        )

    return VerifyOutcome(
        result=result,
        score=points / 100,
        reasons=tuple(reasons),
        signals=penalties,
        receipt=receipt,
        public_fields=public_fields,
    )


def _record_scoring_time(
    deps: VerifyDependencies,
    started: float | None,
    chain_before: float,
) -> None:
    if started is None or deps.stage_recorder is None:
        return
    elapsed = (perf_counter() - started) * 1000
    elapsed -= deps.stage_recorder.total("chain_call") - chain_before
    deps.stage_recorder.record("scoring", max(0.0, elapsed))


def _soft_reasons(
    duplicate_penalty: int,
    pattern_penalty: int,
    scans: list[tuple[str, int]],
    geo: str,
    cfg: VerificationConfig,
    date_penalty: int,
    manufacturing_date: int,
    registered_at: int,
    state_penalty: int,
    state: int,
    activated: bool,
    now: int,
) -> list[Reason]:
    reasons: list[Reason] = []
    if duplicate_penalty:
        reasons.append(Reason.DUPLICATE_BATCH)

    if pattern_penalty:
        recent = [(item_geo, ts) for item_geo, ts in scans if ts >= now - cfg.window]
        distinct = len({item_geo for item_geo, _ in recent} | {geo})
        if distinct > 1:
            reasons.append(Reason.MULTI_LOCATION)
        if len(recent) + 1 > cfg.burst:
            reasons.append(Reason.SCAN_BURST)

    if date_penalty:
        reasons.append(
            Reason.DATE_IMPLAUSIBLE
            if manufacturing_date > registered_at
            else Reason.TOO_RECENT
        )
    if state_penalty:
        if activated:
            reasons.append(Reason.ALREADY_ACTIVATED)
        if state == 2:
            reasons.append(Reason.UNDER_REVIEW)
    return reasons
