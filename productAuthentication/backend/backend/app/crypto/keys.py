import os
from typing import Protocol

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.keywrap import aes_key_unwrap, aes_key_wrap


class KeyWrapper(Protocol):
    def wrap(self, dek: bytes) -> bytes: ...

    def unwrap(self, wrapped: bytes) -> bytes: ...


class LocalKeyWrapper:
    """Development-only wrapper; production must use a KMS or HSM."""

    def __init__(self, kek: bytes):
        if len(kek) != 32:
            raise ValueError("AES-256 KEK must be 32 bytes")
        self._kek = bytes(kek)

    def wrap(self, dek: bytes) -> bytes:
        return aes_key_wrap(self._kek, dek)

    def unwrap(self, wrapped: bytes) -> bytes:
        return aes_key_unwrap(self._kek, wrapped)


def new_dek() -> bytes:
    return os.urandom(32)


def derive_dek(master: bytes, pid: int) -> bytes:
    if not 0 <= pid < 2**256:
        raise ValueError("pid must fit in uint256")
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=b"prodauth-dek|" + pid.to_bytes(32, "big"),
    ).derive(master)


def rewrap(old: KeyWrapper, new: KeyWrapper, wrapped: bytes) -> bytes:
    return new.wrap(old.unwrap(wrapped))
