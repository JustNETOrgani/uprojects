from app.core.config import TAU_HI, TAU_LO

from .types import Result


def cs_points(penalties: dict[str, int]) -> int:
    if any(not isinstance(value, int) or value < 0 for value in penalties.values()):
        raise ValueError("Risk penalties must be non-negative integers")
    return max(0, 100 - sum(penalties.values()))


def decide(
    points: int,
    tau_lo: int = TAU_LO,
    tau_hi: int = TAU_HI,
    full: bool = True,
) -> Result:
    if not 0 <= points <= 100:
        raise ValueError("Risk index points must be between 0 and 100")
    if tau_lo > tau_hi:
        raise ValueError("tau_lo must not exceed tau_hi")
    if points >= tau_hi:
        return Result.AUTHENTIC if full else Result.RECORD_VALID
    if points >= tau_lo:
        return Result.SUSPICIOUS
    return Result.COUNTERFEIT
