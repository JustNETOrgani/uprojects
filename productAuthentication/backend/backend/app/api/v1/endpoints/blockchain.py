from typing import Any
from fastapi import APIRouter, Depends, HTTPException, status
from app.core.security import get_current_active_user
from app.models.user import User, UserRole
from app.services.blockchain_service import BlockchainService
from app.chain_client import ChainClient
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal
from web3 import Web3

router = APIRouter()
blockchain_service = BlockchainService()


class ManufacturerTransactionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["register", "suspend", "revoke"]
    address: str = Field(pattern=r"^0x[a-fA-F0-9]{40}$")
    certHash: str | None = Field(default=None, pattern=r"^0x[a-fA-F0-9]{64}$")


@router.post("/manufacturers/transaction")
async def manufacturer_transaction(
    request: ManufacturerTransactionRequest,
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    if current_user.role not in (UserRole.ADMIN, UserRole.CERTIFIER) or not current_user.wallet_address:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sign in with the contract certifier wallet",
        )
    if request.action == "register" and (
        not request.certHash or int(request.certHash, 16) == 0
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A non-zero 32-byte certificate hash is required",
        )
    try:
        chain = ChainClient.connect()
        if chain.wallet_role(current_user.wallet_address) not in ("admin", "certifier"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Wallet is not an authorized certifier",
            )
        address = Web3.to_checksum_address(request.address)
        if request.action == "register":
            function = chain.contract.functions.registerManufacturer(
                address, bytes.fromhex(request.certHash[2:])
            )
        elif request.action == "suspend":
            function = chain.contract.functions.suspendManufacturer(address)
        else:
            function = chain.contract.functions.revokeManufacturer(address)
        return {
            "from": Web3.to_checksum_address(current_user.wallet_address),
            "to": chain.contract_address,
            "data": function._encode_transaction_data(),
            "chainId": chain.chain_id,
        }
    except (ConnectionError, OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not prepare the manufacturer transaction",
        ) from exc


async def get_blockchain_service():
    """Get initialized blockchain service"""
    # Create a new instance each time to ensure fresh configuration
    service = BlockchainService()
    await service.initialize()
    return service


@router.get("/status")
async def get_blockchain_status(
    current_user: User = Depends(get_current_active_user),
) -> Any:
    """Get blockchain network status."""
    try:
        service = await get_blockchain_service()
        network_info = await service.get_network_info()
        return network_info
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error getting blockchain status: {str(e)}",
        )


@router.get("/products/count")
async def get_total_products(
    current_user: User = Depends(get_current_active_user),
) -> Any:
    """total number of products on blockchain."""
    try:
        service = await get_blockchain_service()
        total = await service.get_total_products()
        return {"total_products": total}
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error getting total products: {str(e)}",
        )


@router.get("/products/{product_id}")
async def get_blockchain_product(
    product_id: int, current_user: User = Depends(get_current_active_user)
) -> Any:
    """product details from blockchain."""
    try:
        chain = ChainClient.connect()
        record = chain.product_record(product_id)
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Product not found on blockchain",
            )
        return {
            "productId": product_id,
            "manufacturer": record.manufacturer,
            "ipfsDigest": "0x" + record.ipfs_digest.hex(),
            "metadataHash": "0x" + record.metadata_hash.hex(),
            "batchNo": str(record.batch_no),
            "batchSize": str(record.batch_size),
            "registeredAt": record.registered_at,
            "blockNumber": record.block_number,
            "state": record.state,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error getting product from blockchain: {str(e)}",
        )


@router.get("/admin/network-info")
async def get_detailed_network_info(
    current_user: User = Depends(get_current_active_user),
) -> Any:
    """Get detailed blockchain network information (admin only)."""
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admins can access detailed network information",
        )

    try:
        service = await get_blockchain_service()
        network_info = await service.get_network_info()
        total_products = await service.get_total_products()

        return {
            **network_info,
            "total_products": total_products,
            "contract_address": service.contract_address,
        }
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error getting network information: {str(e)}",
        )
