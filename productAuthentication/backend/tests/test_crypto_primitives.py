import asyncio
import hashlib
import os
import time

import httpx
import pytest
import base58
from cryptography.exceptions import InvalidTag
from eth_account import Account

from app.crypto import aead, binding
from app.crypto.eip712 import recover, sign
from app.crypto.keys import LocalKeyWrapper, new_dek, rewrap
from app.ipfs_client import (
    ENCRYPTED_BLOB_SIZE,
    FetchStatus,
    IPFSClient,
    cid_to_digest32,
    digest32_to_cid,
    pack_object,
    parse_object,
)
from app.core.config import settings


def test_aead_round_trip_and_fixed_ciphertext_size():
    dek = new_dek()
    aad = aead.build_aad(17, "0x" + "12" * 20, 31337)
    encrypted = aead.encrypt(dek, b"private details", aad)

    assert aead.decrypt(dek, encrypted, aad) == b"private details"
    assert len(encrypted) == aead.NONCE_SIZE + aead.PAD_SIZE + aead.TAG_SIZE
    assert len(aead.encrypt(dek, b"different length", aad)) == len(encrypted)


def test_aead_rejects_wrong_aad_key_and_tampered_tag():
    dek = new_dek()
    aad = aead.build_aad(17, "0x" + "12" * 20, 31337)
    encrypted = aead.encrypt(dek, b"private details", aad)

    with pytest.raises(InvalidTag):
        aead.decrypt(dek, encrypted, aad + b"wrong")
    with pytest.raises(InvalidTag):
        aead.decrypt(new_dek(), encrypted, aad)
    with pytest.raises(InvalidTag):
        aead.decrypt(dek, encrypted[:-1] + bytes([encrypted[-1] ^ 1]), aad)
    with pytest.raises(ValueError):
        aead.decrypt(dek, encrypted[: aead.NONCE_SIZE + aead.TAG_SIZE - 1], aad)


def test_aead_uses_unique_nonces_for_one_hundred_thousand_encryptions():
    dek = new_dek()
    aad = aead.build_aad(17, "0x" + "12" * 20, 31337)
    nonces = {
        aead.encrypt(dek, b"x", aad)[: aead.NONCE_SIZE]
        for _ in range(100_000)
    }

    assert len(nonces) == 100_000


def test_aes_key_wrap_and_rewrap_preserve_the_data_key():
    first = LocalKeyWrapper(os.urandom(32))
    second = LocalKeyWrapper(os.urandom(32))
    dek = new_dek()
    wrapped = first.wrap(dek)
    rewrapped = rewrap(first, second, wrapped)

    assert rewrapped != wrapped
    assert second.unwrap(rewrapped) == dek


def test_eip712_sign_and_recover_and_domain_separation():
    account = Account.create()
    domain = {
        "name": "AntiCounterfeit",
        "version": "1",
        "chainId": 31337,
        "verifyingContract": "0x" + "12" * 20,
    }
    message = {
        "productId": 7,
        "ipfsDigest": b"\x01" * 32,
        "metadataHash": b"\x02" * 32,
        "commit": b"\x03" * 32,
        "manufacturer": account.address,
        "batchNo": 10,
        "batchSize": 100,
        "nonce": 4,
        "deadline": 1_900_000_000,
    }

    signature = sign(account.key.hex(), domain, message)
    assert recover(domain, message, signature).lower() == account.address.lower()
    assert recover({**domain, "chainId": 1}, message, signature).lower() != account.address.lower()
    assert recover(
        {**domain, "verifyingContract": "0x" + "34" * 20},
        message,
        signature,
    ).lower() != account.address.lower()
    assert recover(domain, {**message, "nonce": 5}, signature).lower() != account.address.lower()


@pytest.mark.parametrize(
    "payload",
    ["", "PA2:7", "PA1:x", "PA1:-1", "PA1:7:" + "11" * 16, "PS1:" + "11" * 16, "PA1:" + "9" * 78],
)
def test_decode_id_code_rejects_malformed_values(payload):
    assert binding.decode_id_code(payload) is None


@pytest.mark.parametrize(
    "payload",
    ["", "PS2:" + "11" * 16, "PS1:" + "11" * 15, "PS1:" + "gg" * 16, "PA1:7", "PS1:" + "11" * 16 + ":x"],
)
def test_decode_secret_code_rejects_malformed_values(payload):
    assert binding.decode_secret_code(payload) is None


def test_qr_binding_round_trip_and_product_specific_commitment():
    secret = binding.new_secret()

    assert binding.decode_id_code(binding.encode_id_code(17)) == 17
    assert binding.decode_secret_code(binding.encode_secret_code(secret)) == secret
    assert binding.commitments_match(
        binding.commitment(secret, 17),
        binding.commitment(secret, 17),
    )
    assert not binding.commitments_match(
        binding.commitment(secret, 17),
        binding.commitment(secret, 18),
    )


def test_ipfs_cid_digest_round_trip():
    digest = b"\xab" * 32
    cid = digest32_to_cid(digest)
    cid_v0 = base58.b58encode(b"\x12\x20" + digest).decode("ascii")

    assert cid.startswith("b")
    assert cid_to_digest32(cid) == digest
    assert cid_to_digest32(cid_v0) == digest


def test_pack_and_parse_ipfs_object_round_trip():
    public = b'{"productName":"Example"}'
    encrypted = b"\x01" * ENCRYPTED_BLOB_SIZE
    wrapped_dek = b"\x02" * 40

    packed = pack_object(public, encrypted, wrapped_dek)

    assert parse_object(packed) == (public, encrypted, wrapped_dek)


@pytest.mark.parametrize(
    "blob",
    [
        b"",
        b"\x00" * 5,
        (100).to_bytes(4, "big") + b"short" + b"\x00" * ENCRYPTED_BLOB_SIZE,
        (1).to_bytes(4, "big")
        + b"p"
        + b"\x00" * ENCRYPTED_BLOB_SIZE
        + b"\x00\xff",
    ],
)
def test_parse_ipfs_object_rejects_malformed_values(blob):
    with pytest.raises(ValueError):
        parse_object(blob)


@pytest.mark.asyncio
async def test_ipfs_put_and_get_validate_the_raw_cid_digest():
    data = b"bounded IPFS test object"
    cid = digest32_to_cid(hashlib.sha256(data).digest())
    requests = []

    async def handler(request):
        requests.append(request)
        if request.url.path.endswith("/add"):
            return httpx.Response(200, json={"Name": "product.bin", "Hash": cid})
        return httpx.Response(200, content=data)

    transport = httpx.MockTransport(handler)
    client = IPFSClient("http://ipfs.test", transport=transport)

    assert await client.put(data) == cid
    assert await client.get(cid) == data
    assert requests[0].url.params["cid-version"] == "1"
    assert requests[0].url.params["raw-leaves"] == "true"
    assert requests[0].url.params["pin"] == "true"


@pytest.mark.asyncio
async def test_ipns_publish_allows_slow_kubo_response():
    requests = []
    ipns_name = "k51qzi5uqu5dexample"

    async def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"Name": ipns_name})

    client = IPFSClient(
        "http://ipfs.test",
        timeout=30,
        transport=httpx.MockTransport(handler),
    )

    assert await client.publish_ipns("bafy-test", "scanlog", "24h", "1h") == ipns_name
    assert requests[0].extensions["timeout"]["read"] == 300
    assert requests[0].extensions["timeout"]["connect"] == 30


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("local", "remote", "gateway", "expected"),
    [
        (None, None, None, FetchStatus.UNAVAILABLE),
        (None, None, b"wrong", FetchStatus.UNAVAILABLE),
        (b"wrong", None, None, FetchStatus.MISMATCH),
        (b"wrong", b"correct", None, FetchStatus.OK),
        (None, None, b"correct", FetchStatus.OK),
    ],
)
async def test_fetch_distinguishes_unavailable_untrusted_and_trusted_sources(
    monkeypatch, local, remote, gateway, expected
):
    monkeypatch.setattr(settings, "PIN_NODES", [{"url": "http://remote", "trusted": True}])
    monkeypatch.setattr(settings, "GATEWAYS", [{"url": "http://gateway", "trusted": False}])
    monkeypatch.setattr(settings, "FETCH_RETRIES", 0)
    monkeypatch.setattr(settings, "FETCH_BUDGET_S", 2.0)
    responses = {"local": local, "remote": remote, "gateway": gateway}

    async def handler(request):
        body = responses[request.url.host]
        if body is None:
            raise httpx.ConnectError("unavailable", request=request)
        return httpx.Response(200, content=body)

    client = IPFSClient("http://local", transport=httpx.MockTransport(handler))
    result = await client.fetch_verified(hashlib.sha256(b"correct").digest())
    assert result.status == expected
    if expected is FetchStatus.OK:
        assert result.data == b"correct"
    else:
        assert result.data is None


@pytest.mark.asyncio
async def test_fetch_budget_leaves_time_for_all_sources(monkeypatch):
    monkeypatch.setattr(settings, "PIN_NODES", [{"url": "http://remote", "trusted": True}])
    monkeypatch.setattr(settings, "GATEWAYS", [{"url": "http://gateway", "trusted": False}])
    monkeypatch.setattr(settings, "FETCH_RETRIES", 0)
    monkeypatch.setattr(settings, "FETCH_BUDGET_S", 0.3)
    tried = []

    async def handler(request):
        tried.append(request.url.host)
        if request.url.host != "gateway":
            await asyncio.sleep(10)
        return httpx.Response(200, content=b"correct")

    started = time.monotonic()
    result = await IPFSClient(
        "http://local", transport=httpx.MockTransport(handler)
    ).fetch_verified(hashlib.sha256(b"correct").digest())
    elapsed = time.monotonic() - started
    assert result.status is FetchStatus.OK
    assert tried == ["local", "remote", "gateway"]
    assert elapsed < 0.6


@pytest.mark.asyncio
async def test_ipfs_put_rejects_objects_over_single_chunk_limit():
    client = IPFSClient("http://ipfs.test")

    with pytest.raises(ValueError, match="exceeds"):
        await client.put(b"x" * (256 * 1024 + 1))
