from __future__ import annotations

from functools import wraps
from time import perf_counter
from typing import Any


STAGES = (
    "qr_decode",
    "chain_call",
    "ipfs_get",
    "hash_signature_checks",
    "scoring",
    "scan_log_write",
)


class StageTimings:
    def __init__(self) -> None:
        self._totals = {stage: 0.0 for stage in STAGES}
        self._counts = {stage: 0 for stage in STAGES}

    def record(self, stage: str, duration_ms: float) -> None:
        if stage not in self._totals:
            raise ValueError(f"Unknown verification timing stage: {stage}")
        self._totals[stage] += duration_ms
        self._counts[stage] += 1

    def total(self, stage: str) -> float:
        return self._totals[stage]

    def as_dict(self) -> dict[str, float]:
        return {stage: round(value, 3) for stage, value in self._totals.items()}

    def counts(self) -> dict[str, int]:
        return dict(self._counts)


class TimedChain:
    def __init__(self, chain: Any, timings: StageTimings) -> None:
        self._chain = chain
        self._timings = timings

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._chain, name)
        if not callable(value):
            return value

        @wraps(value)
        def timed_call(*args: Any, **kwargs: Any) -> Any:
            started = perf_counter()
            try:
                return value(*args, **kwargs)
            finally:
                self._timings.record(
                    "chain_call", (perf_counter() - started) * 1000
                )

        return timed_call
