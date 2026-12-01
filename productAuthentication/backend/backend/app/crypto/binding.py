import hmac
import os
from typing import Optional

from eth_utils import keccak

SECRET_SIZE = 16


def new_secret() -> bytes:
    return os.urandom(SECRET_SIZE)


def commitment(secret: bytes, pid: int) -> bytes:
    if len(secret) != SECRET_SIZE:
        raise ValueError("product secret must be 16 bytes")
    if not 0 <= pid < 2**256:
        raise ValueError("pid must fit in uint256")
    return keccak(secret + pid.to_bytes(32, "big"))


def commitments_match(expected: bytes, actual: bytes) -> bool:
    return len(expected) == len(actual) == 32 and hmac.compare_digest(
        expected, actual
    )


def encode_id_code(pid: int) -> str:
    if not 0 <= pid < 2**256:
        raise ValueError("pid must fit in uint256")
    return f"PA1:{pid}"


def encode_secret_code(secret: bytes) -> str:
    if len(secret) != SECRET_SIZE:
        raise ValueError("product secret must be 16 bytes")
    return f"PS1:{secret.hex()}"


def decode_id_code(payload: str) -> Optional[int]:
    try:
        tag, pid_text = payload.split(":")
        if tag != "PA1" or not pid_text.isascii() or not pid_text.isdecimal():
            return None
        pid = int(pid_text)
        return pid if 0 <= pid < 2**256 else None
    except (AttributeError, TypeError, ValueError):
        return None


def decode_secret_code(payload: str) -> Optional[bytes]:
    try:
        tag, secret_text = payload.split(":")
        if tag != "PS1" or len(secret_text) != SECRET_SIZE * 2:
            return None
        return bytes.fromhex(secret_text)
    except (AttributeError, TypeError, ValueError):
        return None
