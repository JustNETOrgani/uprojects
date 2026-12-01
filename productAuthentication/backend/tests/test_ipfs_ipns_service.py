import json

import pytest

from app.services.ipfs_service import IPFSService


IPNS_NAME = "k51qzi5uqu5dexample"
IPFS_CID = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3j4w3l5example"


@pytest.mark.asyncio
async def test_store_product_creates_stable_ipns_key_and_publishes_cid(monkeypatch):
    service = IPFSService()
    requests = []

    async def fake_request(endpoint, method="POST", params=None, files=None):
        requests.append((endpoint, params))
        if endpoint == "add":
            return {
                "success": True,
                "data": json.dumps({"Hash": IPFS_CID, "Size": "123"}),
            }
        if endpoint == "pin/add":
            return {"success": True, "data": "{}"}
        if endpoint == "key/list":
            return {"success": True, "data": '{"Keys":[]}'}
        if endpoint == "key/gen":
            return {
                "success": True,
                "data": json.dumps({"Name": "product-7", "Id": IPNS_NAME}),
            }
        if endpoint == "name/publish":
            return {
                "success": True,
                "data": json.dumps({"Name": IPNS_NAME, "Value": f"/ipfs/{IPFS_CID}"}),
            }
        raise AssertionError(f"Unexpected IPFS API endpoint: {endpoint}")

    monkeypatch.setattr(service, "_make_request", fake_request)
    result = await service.store_product_data({"id": 7, "product_name": "Widget"})

    assert result["success"] is True
    assert result["ipns_name"] == IPNS_NAME
    assert result["ipfs_hash"] == IPFS_CID
    assert [endpoint for endpoint, _ in requests] == [
        "add",
        "pin/add",
        "key/list",
        "key/gen",
        "name/publish",
    ]
    assert requests[-1][1]["key"] == "product-7"
    assert requests[-1][1]["arg"] == f"/ipfs/{IPFS_CID}"


@pytest.mark.asyncio
async def test_store_product_reuses_existing_ipns_key(monkeypatch):
    service = IPFSService()
    requests = []

    async def fake_request(endpoint, method="POST", params=None, files=None):
        requests.append(endpoint)
        if endpoint == "add":
            return {"success": True, "data": json.dumps({"Hash": IPFS_CID})}
        if endpoint == "pin/add":
            return {"success": True, "data": "{}"}
        if endpoint == "key/list":
            return {
                "success": True,
                "data": json.dumps(
                    {"Keys": [{"Name": "product-7", "Id": IPNS_NAME}]}
                ),
            }
        if endpoint == "name/publish":
            return {
                "success": True,
                "data": json.dumps({"Name": IPNS_NAME, "Value": f"/ipfs/{IPFS_CID}"}),
            }
        raise AssertionError(f"Unexpected IPFS API endpoint: {endpoint}")

    monkeypatch.setattr(service, "_make_request", fake_request)
    result = await service.store_product_data(
        {"id": 7, "product_name": "Updated widget"},
        ipns_name=IPNS_NAME,
    )

    assert result["success"] is True
    assert result["ipns_name"] == IPNS_NAME
    assert "key/gen" not in requests


@pytest.mark.asyncio
async def test_retrieve_product_data_resolves_ipns_to_latest_cid(monkeypatch):
    service = IPFSService()

    async def fake_request(endpoint, method="POST", params=None, files=None):
        if endpoint == "name/resolve":
            assert params["arg"] == IPNS_NAME
            return {
                "success": True,
                "data": json.dumps({"Path": f"/ipfs/{IPFS_CID}"}),
            }
        if endpoint == "cat":
            assert params["arg"] == f"/ipfs/{IPFS_CID}"
            return {
                "success": True,
                "data": json.dumps(
                    {
                        "type": "product",
                        "version": "2.0",
                        "product": {"id": 7, "product_name": "Latest widget"},
                    }
                ),
            }
        raise AssertionError(f"Unexpected IPFS API endpoint: {endpoint}")

    monkeypatch.setattr(service, "_make_request", fake_request)
    result = await service.retrieve_product_data_from_ipns(IPNS_NAME)

    assert result["success"] is True
    assert result["ipns_name"] == IPNS_NAME
    assert result["ipfs_hash"] == IPFS_CID
    assert result["product_data"]["product_name"] == "Latest widget"
