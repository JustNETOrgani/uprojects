from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from app.core.config import PARAMS, PENALTY


def p_dup(batch_count: int, batch_size: int, same_meta_other_pids: int) -> int:
    return (
        PENALTY["dup_major"]
        if same_meta_other_pids > 0 or batch_count > batch_size
        else 0
    )


def p_pattern(
    scans: list[tuple[str, int]],
    geo: str,
    now: int,
    theta: int = PARAMS["theta"],
    window: int = PARAMS["window"],
    burst: int = PARAMS["burst"],
) -> int:
    recent = [(place, ts) for place, ts in scans if ts >= now - window]
    # The current scan counts: its own place and the scan itself.
    distinct_locations = len({place for place, _ in recent} | {geo})
    geographic = (
        0
        if distinct_locations <= 1
        else (
            PENALTY["geo_minor"]
            if distinct_locations <= theta
            else PENALTY["geo_major"]
        )
    )
    velocity = PENALTY["burst"] if len(recent) + 1 > burst else 0
    return max(geographic, velocity)


def manufacturing_timestamp(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("manufacturingDate must be a date or Unix timestamp")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        if value.isdecimal():
            return int(value)
        try:
            parsed = date.fromisoformat(value)
            return int(
                datetime(
                    parsed.year,
                    parsed.month,
                    parsed.day,
                    tzinfo=timezone.utc,
                ).timestamp()
            )
        except ValueError:
            try:
                parsed_datetime = datetime.fromisoformat(
                    value.replace("Z", "+00:00")
                )
            except ValueError as exc:
                raise ValueError(
                    "manufacturingDate must be a date or Unix timestamp"
                ) from exc
            if parsed_datetime.tzinfo is None:
                parsed_datetime = parsed_datetime.replace(tzinfo=timezone.utc)
            return int(parsed_datetime.timestamp())
    raise ValueError("manufacturingDate must be a date or Unix timestamp")


def p_date(
    manufacturing_date: int,
    registered_at: int,
    now: int,
    min_age: int = PARAMS["min_age"],
) -> int:
    if manufacturing_date > registered_at:
        return PENALTY["date_future"]
    if now - registered_at < min_age:
        return PENALTY["date_recent"]
    return 0


def p_state(state: int, activated: bool) -> int:
    base = PENALTY["under_review"] if state == 2 else 0
    return max(base, PENALTY["activated"]) if activated else base
