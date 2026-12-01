import hashlib
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import settings
from app.ipfs_client import IPFSClient, digest32_to_cid
from app.pinaudit import audit_digest
from app.recover import recover


@pytest.mark.asyncio
async def test_audit_repins_missing_node_from_verified_replica(monkeypatch, caplog):
    data = b"registered object"
    digest = hashlib.sha256(data).digest()
    cid = digest32_to_cid(digest)
    repaired = []
    monkeypatch.setattr(settings, "PIN_NODES", [{"url": "http://remote", "trusted": True}])
    monkeypatch.setattr(settings, "GATEWAYS", [])
    monkeypatch.setattr(settings, "REPLICATION_MIN", 2)
    monkeypatch.setattr(settings, "FETCH_RETRIES", 0)

    async def handler(request):
        if request.url.path.endswith("/pin/ls"):
            if request.url.host == "local":
                return httpx.Response(200, json={"Keys": {cid: {"Type": "recursive"}}})
            return httpx.Response(500, json={"Message": "not pinned"})
        if request.url.path.endswith("/cat"):
            return httpx.Response(200, content=data)
        if request.url.path.endswith("/add"):
            repaired.append(request.url.host)
            return httpx.Response(200, json={"Hash": cid})
        raise AssertionError(request.url.path)

    ipfs = IPFSClient("http://local", transport=httpx.MockTransport(handler))
    result = await audit_digest(ipfs, digest)
    assert result["replicas_before"] == 1
    assert result["replicas_after"] == 2
    assert repaired == ["remote"]
    assert "below minimum" in caplog.text


@pytest.mark.asyncio
async def test_audit_does_not_repin_unverified_data(monkeypatch):
    digest = hashlib.sha256(b"correct").digest()
    monkeypatch.setattr(settings, "PIN_NODES", [])
    monkeypatch.setattr(settings, "GATEWAYS", [])
    monkeypatch.setattr(settings, "FETCH_RETRIES", 0)

    async def handler(request):
        if request.url.path.endswith("/pin/ls"):
            return httpx.Response(500, json={"Message": "not pinned"})
        if request.url.path.endswith("/cat"):
            return httpx.Response(200, content=b"wrong")
        raise AssertionError("unverified data must not be pinned")

    result = await audit_digest(
        IPFSClient("http://local", transport=httpx.MockTransport(handler)), digest
    )
    assert result["replicas_after"] == 0


@pytest.mark.asyncio
async def test_recover_requires_registered_digest_and_matching_archive(tmp_path, monkeypatch):
    data = b"archive object"
    digest = hashlib.sha256(data).digest()
    cid = digest32_to_cid(digest)
    monkeypatch.setattr(settings, "PIN_NODES", [])
    archive = tmp_path / f"{digest.hex()}.bin"
    archive.write_bytes(b"wrong")
    chain = SimpleNamespace(
        next_product_id=lambda: 2,
        product_record=lambda product_id: SimpleNamespace(ipfs_digest=digest),
    )
    requests = []

    async def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"Hash": cid})

    ipfs = IPFSClient("http://local", transport=httpx.MockTransport(handler))
    with pytest.raises(ValueError, match="does not match"):
        await recover(tmp_path, digest, chain, ipfs)
    assert requests == []
    with pytest.raises(ValueError, match="not registered"):
        await recover(tmp_path, b"\x01" * 32, chain, ipfs)
    archive.write_bytes(data)
    assert await recover(tmp_path, digest, chain, ipfs) == cid
    assert len(requests) == 1
