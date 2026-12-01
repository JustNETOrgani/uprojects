from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from web3.exceptions import ContractLogicError

from app.api.v1.endpoints import registration
from app.chain_client import ManufacturerRoleRequiredError
from app.api.v1.endpoints.registration import SubmitRegistrationRequest
from app.models.user import UserRole


def test_stale_reused_blockchain_ids_are_detached_without_deleting_products():
    stale_product = SimpleNamespace(id=1, blockchain_id=2, product_name="Old product")
    current_product = SimpleNamespace(id=2, blockchain_id=2, product_name="New product")

    detached = registration._detach_stale_blockchain_links(
        [stale_product, current_product],
        current_product,
    )

    assert detached == 1
    assert stale_product.blockchain_id is None
    assert stale_product.product_name == "Old product"
    assert current_product.blockchain_id == 2


class FailedRegistrationService:
    def __init__(self, error):
        self.error = error

    def submit(self, *args, **kwargs):
        raise self.error


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status_code", "message"),
    [
        (
            ManufacturerRoleRequiredError("MANUFACTURER_ROLE is missing"),
            403,
            "MANUFACTURER_ROLE is missing",
        ),
        (
            ContractLogicError("execution reverted: Not manufacturer"),
            409,
            "The contract rejected this registration.",
        ),
    ],
)
async def test_chain_rejections_are_not_reported_as_database_save_failures(
    monkeypatch, error, status_code, message
):
    async def get_failed_service():
        return FailedRegistrationService(error)

    monkeypatch.setattr(registration, "_get_registration_service", get_failed_service)
    user = SimpleNamespace(
        role=UserRole.MANUFACTURER,
        wallet_address="0x" + "12" * 20,
    )
    request = SubmitRegistrationRequest(
        prepId="prepared-registration-1234",
        signature="0x" + "00" * 65,
        transactionHash="0x" + "11" * 32,
    )

    with pytest.raises(HTTPException) as exc_info:
        await registration.submit_registration(request, user, db=None)

    assert exc_info.value.status_code == status_code
    assert message in exc_info.value.detail
    assert "product record could not be saved" not in exc_info.value.detail
