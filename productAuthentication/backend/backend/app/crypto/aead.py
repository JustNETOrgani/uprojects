import os
import struct

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PAD_SIZE = 4096
SCHEMA_VERSION = 1
NONCE_SIZE = 12
TAG_SIZE = 16
KEY_SIZE = 32


def build_aad(
    pid: int,
    manufacturer: str,
    chain_id: int,
    schema: int = SCHEMA_VERSION,
) -> bytes:
    if not 0 <= pid < 2**256:
        raise ValueError("pid must fit in uint256")
    if not 0 <= chain_id < 2**256:
        raise ValueError("chain_id must fit in uint256")
    if not 0 <= schema < 2**16:
        raise ValueError("schema must fit in uint16")

    address = manufacturer.removeprefix("0x")
    if len(address) != 40:
        raise ValueError("manufacturer must be a 20-byte Ethereum address")
    try:
        address_bytes = bytes.fromhex(address)
    except ValueError as exc:
        raise ValueError("manufacturer must be a valid hexadecimal address") from exc

    return (
        pid.to_bytes(32, "big")
        + address_bytes
        + chain_id.to_bytes(32, "big")
        + schema.to_bytes(2, "big")
    )


def pad(data: bytes, size: int = PAD_SIZE) -> bytes:
    if len(data) + 4 > size:
        raise ValueError("plaintext too large for fixed pad size")
    return struct.pack(">I", len(data)) + data + b"\x00" * (size - 4 - len(data))


def unpad(padded: bytes) -> bytes:
    if len(padded) < 4:
        raise ValueError("padded plaintext is truncated")
    (length,) = struct.unpack(">I", padded[:4])
    if length > len(padded) - 4:
        raise ValueError("padded plaintext length is invalid")
    return padded[4 : 4 + length]


def encrypt(dek: bytes, plaintext: bytes, aad: bytes) -> bytes:
    if len(dek) != KEY_SIZE:
        raise ValueError("AES-256-GCM requires a 32-byte DEK")

    # Each product has its own DEK, so nonce reuse across different products
    # does not reuse a nonce under the same key.
    nonce = os.urandom(NONCE_SIZE)
    ciphertext_and_tag = AESGCM(dek).encrypt(nonce, pad(plaintext), aad)
    return nonce + ciphertext_and_tag


def decrypt(dek: bytes, blob: bytes, aad: bytes) -> bytes:
    if len(dek) != KEY_SIZE:
        raise ValueError("AES-256-GCM requires a 32-byte DEK")
    if len(blob) < NONCE_SIZE + TAG_SIZE:
        raise ValueError("encrypted blob is truncated")

    nonce, ciphertext_and_tag = blob[:NONCE_SIZE], blob[NONCE_SIZE:]
    return unpad(AESGCM(dek).decrypt(nonce, ciphertext_and_tag, aad))
