from typing import Any, Dict

from app.models.product import Product
from app.services.ipfs_service import IPFSService


def product_to_document(product: Product) -> Dict[str, Any]:
    """Create the canonical JSON representation published to IPFS/IPNS."""
    return {
        "id": product.id,
        "blockchain_id": product.blockchain_id,
        "product_name": product.product_name,
        "manufacturing_date": (
            product.manufacturing_date.isoformat()
            if product.manufacturing_date
            else None
        ),
        "batch_number": product.batch_number,
        "category": product.category,
        "qr_code_hash": product.qr_code_hash,
        "qr_code_path": product.qr_code_path,
        "is_active": product.is_active,
        "created_at": product.created_at.isoformat() if product.created_at else None,
        "updated_at": product.updated_at.isoformat() if product.updated_at else None,
    }


async def publish_product_snapshot(product: Product) -> Dict[str, Any]:
    result = await IPFSService().store_product_data(
        product_to_document(product),
        ipns_name=product.ipns_name,
    )
    if not result.get("success"):
        raise RuntimeError(
            f"Could not publish product {product.id} to IPFS/IPNS: "
            f"{result.get('error', 'unknown IPFS error')}"
        )

    product.ipfs_hash = result["ipfs_hash"]
    product.ipfs_url = result["ipfs_url"]
    product.ipns_name = result["ipns_name"]
    return result


async def retrieve_product_snapshot(product: Product) -> Dict[str, Any]:
    service = IPFSService()
    if product.ipns_name:
        return await service.retrieve_product_data_from_ipns(product.ipns_name)
    if product.ipfs_hash:
        return await service.retrieve_product_data(product.ipfs_hash)
    return {"success": False, "error": "Product has no IPFS CID or IPNS name"}
