from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from eth_utils import keccak

from app.crypto.binding import (
    commitments_match,
    commitment,
    decode_id_code,
    decode_secret_code,
)
from app.crypto.eip712 import recover
from app.ipfs_client import (
    FetchStatus,
    parse_object,
)

from .types import Reason


@dataclass
class VerificationContext:
    qr: str
    chain: Any
    ipfs: Any
    mode: str = "full"
    qr_secret: str | None = None
    pid: int | None = None
    secret: bytes | None = None
    record: Any = None
    object_bytes: bytes | None = None
    public_bytes: bytes | None = None
    encrypted_blob: bytes | None = None
    wrapped_dek: bytes | None = None
    public_fields: dict[str, Any] | None = None


def g_qr(ctx: VerificationContext) -> Reason | None:
    pid = decode_id_code(ctx.qr)
    if pid is None:
        return Reason.QR_INVALID
    ctx.pid = pid
    if ctx.mode == "record-only":
        return None
    secret = decode_secret_code(ctx.qr_secret) if ctx.qr_secret else None
    if secret is None:
        return Reason.QR_INVALID
    ctx.secret = secret
    return None


def g_chain(ctx: VerificationContext) -> Reason | None:
    assert ctx.pid is not None
    ctx.record = ctx.chain.verification_record(ctx.pid)
    return None if ctx.record is not None else Reason.NOT_ON_CHAIN


async def g_ipfs(ctx: VerificationContext) -> Reason | None:
    assert ctx.record is not None
    fetched = await ctx.ipfs.fetch_verified(ctx.record.ipfs_digest)
    if fetched.status == FetchStatus.UNAVAILABLE:
        return Reason.STORAGE_UNAVAILABLE
    if fetched.status == FetchStatus.MISMATCH:
        return Reason.IPFS_MISMATCH
    obj = fetched.data
    if obj is None or hashlib.sha256(obj).digest() != ctx.record.ipfs_digest:
        return Reason.IPFS_MISMATCH
    try:
        public_bytes, encrypted_blob, wrapped_dek = parse_object(obj)
    except ValueError:
        return Reason.IPFS_MISMATCH
    ctx.object_bytes = obj
    ctx.public_bytes = public_bytes
    ctx.encrypted_blob = encrypted_blob
    ctx.wrapped_dek = wrapped_dek
    return None


def g_consistency(
    ctx: VerificationContext,
    *,
    skip_hash_check: bool = False,
) -> Reason | None:
    assert ctx.record is not None
    assert ctx.public_bytes is not None
    if not skip_hash_check and keccak(ctx.public_bytes) != ctx.record.metadata_hash:
        return Reason.METADATA_MISMATCH
    try:
        public_fields = json.loads(ctx.public_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return Reason.METADATA_MISMATCH
    if not isinstance(public_fields, dict):
        return Reason.METADATA_MISMATCH
    ctx.public_fields = public_fields
    return None


def g_signer(ctx: VerificationContext) -> Reason | None:
    assert ctx.record is not None
    record = ctx.record
    message = {
        "productId": ctx.pid,
        "ipfsDigest": record.ipfs_digest,
        "metadataHash": record.metadata_hash,
        "commit": record.commit,
        "manufacturer": record.manufacturer,
        "batchNo": record.batch_no,
        "batchSize": record.batch_size,
        "nonce": record.nonce,
        "deadline": record.deadline,
    }
    try:
        signer = recover(ctx.chain.eip712_domain(), message, record.signature)
    except (TypeError, ValueError):
        return Reason.SIGNER_INVALID
    if signer.lower() != record.manufacturer.lower():
        return Reason.SIGNER_INVALID
    if not ctx.chain.is_active_manufacturer_at(
        signer, record.block_number
    ):
        return Reason.SIGNER_INVALID
    return None


def g_secret(ctx: VerificationContext) -> Reason | None:
    if ctx.mode == "record-only":
        return None
    assert ctx.pid is not None
    assert ctx.secret is not None
    assert ctx.record is not None
    expected = commitment(ctx.secret, ctx.pid)
    return (
        None
        if commitments_match(expected, ctx.record.commit)
        else Reason.SECRET_MISMATCH
    )
