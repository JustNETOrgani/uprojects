from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Result(str, Enum):
    AUTHENTIC = "Authentic"
    SUSPICIOUS = "Suspicious"
    COUNTERFEIT = "Counterfeit"
    INCONCLUSIVE = "Inconclusive"
    RECORD_VALID = "RecordValid"  # record-only (retailer) mode: never Authentic


class Reason(str, Enum):
    QR_INVALID = "QR_INVALID"
    NOT_ON_CHAIN = "NOT_ON_CHAIN"
    IPFS_MISMATCH = "IPFS_MISMATCH"
    STORAGE_UNAVAILABLE = "STORAGE_UNAVAILABLE"
    METADATA_MISMATCH = "METADATA_MISMATCH"
    SIGNER_INVALID = "SIGNER_INVALID"
    SECRET_MISMATCH = "SECRET_MISMATCH"
    DUPLICATE_BATCH = "DUPLICATE_BATCH"
    MULTI_LOCATION = "MULTI_LOCATION"
    SCAN_BURST = "SCAN_BURST"
    DATE_IMPLAUSIBLE = "DATE_IMPLAUSIBLE"
    TOO_RECENT = "TOO_RECENT"
    ALREADY_ACTIVATED = "ALREADY_ACTIVATED"
    UNDER_REVIEW = "UNDER_REVIEW"


@dataclass(frozen=True)
class VerifyOutcome:
    result: Result
    score: float | None
    reasons: tuple[Reason, ...] = ()
    signals: dict[str, int] = field(default_factory=dict)
    receipt: dict[str, Any] | None = None
    public_fields: dict[str, Any] | None = None
