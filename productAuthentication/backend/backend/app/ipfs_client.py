import base64
import asyncio
import hashlib
import logging
import time
from dataclasses import dataclass
from enum import Enum
from typing import Optional

import base58
import httpx

from app.core.config import settings
from app.crypto.aead import NONCE_SIZE, PAD_SIZE, TAG_SIZE

MAX_OBJECT_SIZE = 256 * 1024
RAW_CODEC = 0x55
SHA2_256 = 0x12
MULTIHASH_LENGTH = 32
ENCRYPTED_BLOB_SIZE = NONCE_SIZE + PAD_SIZE + TAG_SIZE
IPNS_PUBLISH_READ_TIMEOUT = 300.0
logger = logging.getLogger(__name__)
_replication_tasks: set[asyncio.Task] = set()


class FetchStatus(str, Enum):
    OK = "OK"
    UNAVAILABLE = "UNAVAILABLE"
    MISMATCH = "MISMATCH"


@dataclass(frozen=True)
class FetchResult:
    status: FetchStatus
    data: bytes | None = None
    source: str | None = None
    tried: tuple[str, ...] = ()


def _read_varint(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while offset < len(data):
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, offset
        shift += 7
        if shift >= 64:
            break
    raise ValueError("Malformed CID varint")


def _write_varint(value: int) -> bytes:
    if value < 0:
        raise ValueError("Varint value cannot be negative")
    encoded = bytearray()
    while value >= 0x80:
        encoded.append((value & 0x7F) | 0x80)
        value >>= 7
    encoded.append(value)
    return bytes(encoded)


def cid_to_digest32(cid: str) -> bytes:
    """Extract the sha2-256 digest from a raw-codec CIDv1 or dag-pb CIDv0."""
    if cid.startswith("Qm"):
        multihash = base58.b58decode(cid)
        code, offset = _read_varint(multihash, 0)
        length, offset = _read_varint(multihash, offset)
        digest = multihash[offset:]
        if code != SHA2_256 or length != MULTIHASH_LENGTH or len(digest) != length:
            raise ValueError("CIDv0 must contain a sha2-256 multihash")
        return digest

    if not cid.startswith(("b", "B")):
        raise ValueError("Only base32 CIDv1 and base58 CIDv0 are supported")
    try:
        cid_bytes = base64.b32decode(cid[1:].upper() + "=" * (-len(cid[1:]) % 8))
    except Exception as exc:
        raise ValueError("Malformed base32 CIDv1") from exc

    version, offset = _read_varint(cid_bytes, 0)
    codec, offset = _read_varint(cid_bytes, offset)
    hash_code, offset = _read_varint(cid_bytes, offset)
    digest_length, offset = _read_varint(cid_bytes, offset)
    digest = cid_bytes[offset:]

    if version != 1 or codec != RAW_CODEC:
        raise ValueError("CIDv1 must use version 1 and the raw codec")
    if hash_code != SHA2_256 or digest_length != MULTIHASH_LENGTH:
        raise ValueError("CID must contain a sha2-256 multihash")
    if len(digest) != digest_length:
        raise ValueError("Malformed CIDv1 multihash digest")
    return digest


def digest32_to_cid(digest: bytes) -> str:
    if len(digest) != MULTIHASH_LENGTH:
        raise ValueError("sha2-256 digest must be 32 bytes")
    cid_bytes = (
        _write_varint(1)
        + _write_varint(RAW_CODEC)
        + _write_varint(SHA2_256)
        + _write_varint(MULTIHASH_LENGTH)
        + digest
    )
    return "b" + base64.b32encode(cid_bytes).decode("ascii").lower().rstrip("=")


def pack_object(pub_bytes: bytes, encrypted_blob: bytes, wrapped_dek: bytes) -> bytes:
    if len(encrypted_blob) != ENCRYPTED_BLOB_SIZE:
        raise ValueError(
            f"encrypted blob must be exactly {ENCRYPTED_BLOB_SIZE} bytes"
        )
    if len(pub_bytes) >= 2**32:
        raise ValueError("public metadata is too large")
    if len(wrapped_dek) >= 2**16:
        raise ValueError("wrapped DEK is too large")
    return (
        len(pub_bytes).to_bytes(4, "big")
        + pub_bytes
        + encrypted_blob
        + len(wrapped_dek).to_bytes(2, "big")
        + wrapped_dek
    )


def parse_object(blob: bytes) -> tuple[bytes, bytes, bytes]:
    if len(blob) < 6:
        raise ValueError("packed product object is truncated")
    public_length = int.from_bytes(blob[:4], "big")
    public_end = 4 + public_length
    encrypted_end = public_end + ENCRYPTED_BLOB_SIZE
    if encrypted_end + 2 > len(blob):
        raise ValueError("packed product object is missing encrypted data or DEK length")

    wrapped_length = int.from_bytes(blob[encrypted_end : encrypted_end + 2], "big")
    wrapped_end = encrypted_end + 2 + wrapped_length
    if wrapped_end != len(blob):
        raise ValueError("packed product object has invalid wrapped DEK length")
    return (
        blob[4:public_end],
        blob[public_end:encrypted_end],
        blob[encrypted_end + 2 : wrapped_end],
    )


class IPFSClient:
    def __init__(
        self,
        api_url: Optional[str] = None,
        timeout: float = 30.0,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        self.api_url = (
            api_url or settings.IPFS_GATEWAY
        ).rstrip("/") + "/api/v0"
        self.timeout = timeout
        self.transport = transport

    async def put(self, data: bytes, *, replicate: bool = True) -> str:
        if len(data) > MAX_OBJECT_SIZE:
            raise ValueError(f"IPFS object exceeds {MAX_OBJECT_SIZE} bytes")
        async with httpx.AsyncClient(
            timeout=self.timeout, transport=self.transport
        ) as client:
            response = await client.post(
                f"{self.api_url}/add",
                params={
                    "cid-version": "1",
                    "raw-leaves": "true",
                    "pin": "true",
                },
                files={"file": ("product.bin", data, "application/octet-stream")},
            )
        response.raise_for_status()
        try:
            cid = response.json()["Hash"]
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError("IPFS add response did not contain a CID") from exc

        expected_digest = hashlib.sha256(data).digest()
        if cid_to_digest32(cid) != expected_digest:
            raise ValueError("IPFS returned a CID whose digest does not match the data")
        if replicate and settings.PIN_NODES:
            task = asyncio.create_task(self._replicate(data, cid))
            _replication_tasks.add(task)
            task.add_done_callback(_replication_tasks.discard)
        return cid

    async def add_to_node(self, data: bytes, url: str, expected_cid: str) -> None:
        if len(data) > MAX_OBJECT_SIZE:
            raise ValueError(f"IPFS object exceeds {MAX_OBJECT_SIZE} bytes")
        async with httpx.AsyncClient(
            timeout=self.timeout, transport=self.transport
        ) as client:
            response = await client.post(
                f"{url.rstrip('/')}/api/v0/add",
                params={"cid-version": "1", "raw-leaves": "true", "pin": "true"},
                files={"file": ("product.bin", data, "application/octet-stream")},
            )
        response.raise_for_status()
        if response.json()["Hash"] != expected_cid:
            raise ValueError("Remote pin node returned a different CID")

    async def _replicate(self, data: bytes, cid: str) -> None:
        for node in settings.PIN_NODES:
            url = node["url"].rstrip("/")
            if url + "/api/v0" == self.api_url:
                continue
            try:
                await self.add_to_node(data, url, cid)
            except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
                logger.warning("IPFS replication to %s failed: %s", url, exc)

    async def fetch_verified(self, digest: bytes) -> FetchResult:
        cid = digest32_to_cid(digest)
        local_url = self.api_url.removesuffix("/api/v0")
        sources = [(local_url, True)]
        sources.extend(
            (node["url"].rstrip("/"), True)
            for node in settings.PIN_NODES
            if node["url"].rstrip("/") != local_url
        )
        sources.extend((gateway["url"].rstrip("/"), False) for gateway in settings.GATEWAYS)
        deadline = time.monotonic() + settings.FETCH_BUDGET_S
        trusted_mismatch = False
        tried: list[str] = []
        attempts = len(sources) * (settings.FETCH_RETRIES + 1)

        async with httpx.AsyncClient(transport=self.transport) as client:
            for url, trusted in sources:
                for _ in range(settings.FETCH_RETRIES + 1):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    timeout = min(settings.FETCH_TIMEOUT_S, remaining / attempts)
                    attempts -= 1
                    tried.append(url)
                    try:
                        async with asyncio.timeout(timeout):
                            if trusted:
                                request = client.stream(
                                    "POST", f"{url}/api/v0/cat", params={"arg": cid},
                                )
                            else:
                                request = client.stream("GET", f"{url}/ipfs/{cid}")
                            async with request as response:
                                response.raise_for_status()
                                content = bytearray()
                                async for chunk in response.aiter_bytes():
                                    content.extend(chunk)
                                    if len(content) > MAX_OBJECT_SIZE:
                                        raise ValueError("IPFS object exceeds size limit")
                        if hashlib.sha256(content).digest() == digest:
                            return FetchResult(FetchStatus.OK, bytes(content), url, tuple(tried))
                        if trusted:
                            trusted_mismatch = True
                        break
                    except (httpx.HTTPError, OSError, TimeoutError, ValueError) as exc:
                        logger.debug("IPFS fetch from %s failed: %s", url, exc)
        return FetchResult(
            FetchStatus.MISMATCH if trusted_mismatch else FetchStatus.UNAVAILABLE,
            tried=tuple(tried),
        )

    async def get(self, cid: str) -> Optional[bytes]:
        async with httpx.AsyncClient(
            timeout=self.timeout, transport=self.transport
        ) as client:
            async with client.stream(
                "POST",
                f"{self.api_url}/cat",
                params={"arg": cid},
            ) as response:
                if response.status_code == 404:
                    return None
                response.raise_for_status()
                content_length = response.headers.get("Content-Length")
                if content_length and int(content_length) > MAX_OBJECT_SIZE:
                    raise ValueError(f"IPFS object exceeds {MAX_OBJECT_SIZE} bytes")

                chunks = bytearray()
                async for chunk in response.aiter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > MAX_OBJECT_SIZE:
                        raise ValueError(f"IPFS object exceeds {MAX_OBJECT_SIZE} bytes")

        if hashlib.sha256(chunks).digest() != cid_to_digest32(cid):
            raise ValueError("IPFS object failed CID digest integrity validation")
        return bytes(chunks)

    async def ensure_ipns_key(self, name: str) -> str:
        async with httpx.AsyncClient(
            timeout=self.timeout, transport=self.transport
        ) as client:
            response = await client.post(f"{self.api_url}/key/list")
            response.raise_for_status()
            try:
                keys = response.json()["Keys"]
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError("IPFS key list response was malformed") from exc
            existing = next(
                (key for key in keys if key.get("Name") == name), None
            )
            if existing is not None:
                return str(existing["Id"])

            response = await client.post(
                f"{self.api_url}/key/gen",
                params={"arg": name, "type": "ed25519"},
            )
            response.raise_for_status()
            try:
                return str(response.json()["Id"])
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError("IPFS key generation response was malformed") from exc

    async def publish_ipns(
        self,
        cid: str,
        key_name: str,
        lifetime: str,
        ttl: str,
    ) -> str:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(
                self.timeout,
                read=max(self.timeout, IPNS_PUBLISH_READ_TIMEOUT),
            ),
            transport=self.transport,
        ) as client:
            response = await client.post(
                f"{self.api_url}/name/publish",
                params={
                    "arg": f"/ipfs/{cid}",
                    "key": key_name,
                    "allow-offline": "true",
                    "lifetime": lifetime,
                    "ttl": ttl,
                },
            )
        response.raise_for_status()
        try:
            return str(response.json()["Name"])
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError("IPNS publish response did not contain a name") from exc

    async def resolve_ipns(self, name: str) -> str:
        async with httpx.AsyncClient(
            timeout=self.timeout, transport=self.transport
        ) as client:
            response = await client.post(
                f"{self.api_url}/name/resolve",
                params={"arg": f"/ipns/{name}", "recursive": "true"},
            )
        response.raise_for_status()
        try:
            path = response.json()["Path"]
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError("IPNS resolve response did not contain a path") from exc
        if not isinstance(path, str) or not path.startswith("/ipfs/"):
            raise ValueError("IPNS resolved to a non-IPFS path")
        return path.removeprefix("/ipfs/")
