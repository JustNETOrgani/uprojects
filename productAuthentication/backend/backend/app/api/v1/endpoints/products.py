from typing import Any, List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from datetime import datetime
import logging
from app.core.database import get_db
from app.core.security import get_current_active_user
from app.models.user import User, UserRole
from app.models.product import Product
from app.schemas.product import Product as ProductSchema, ProductUpdate
from app.services.qr_service import QRService
from app.services.ipfs_service import IPFSService
from app.services.product_storage_service import (
    publish_product_snapshot,
    retrieve_product_snapshot,
)

from app.models.qrcode import QrCode
from sqlalchemy.orm import selectinload, joinedload

router = APIRouter()
logger = logging.getLogger(__name__)
qr_service = QRService()


@router.get("/", response_model=List[ProductSchema])
async def get_products(
    skip: int = 0,
    limit: int = 100,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> Any:
    """Get list of products."""
    if current_user.role == UserRole.MANUFACTURER:
        products = (
            db.query(Product)
            .filter(Product.manufacturer_id == current_user.id)
            .offset(skip)
            .limit(limit)
            .all()
        )
    else:
        products = (
            db.query(Product)
            .filter(Product.is_active == True)
            .offset(skip)
            .limit(limit)
            .all()
        )
    return products


@router.get("/my-products", response_model=List[ProductSchema])
async def get_my_products(
    current_user: User = Depends(get_current_active_user), db: Session = Depends(get_db)
) -> Any:
    """products for the current manufacturer user."""
    if current_user.role != UserRole.MANUFACTURER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only manufacturers can access their products",
        )

    try:
        products = (
            db.query(Product)
            .filter(Product.manufacturer_id == current_user.id)
            .order_by(Product.created_at.desc())
            .all()
        )

        return products
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error fetching products: {str(e)}",
        )


@router.get("/{product_id}", response_model=ProductSchema)
async def get_product(
    product_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> Any:
    """specific product by ID."""
    product = (
        db.query(Product)
        .filter(Product.id == product_id)
        .first()
    )
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Product not found"
        )

    # Checks if user has access to this product
    if (
        current_user.role == UserRole.MANUFACTURER
        and product.manufacturer_id != current_user.id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Access denied"
        )

    return product


@router.get("/qr/{qr_code_hash}", response_model=ProductSchema)
async def get_product_by_qr_code(
    qr_code_hash: str,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> Any:
    """Getting product by QR code hash."""
    product = (
        db.query(Product)
        .filter(Product.qr_code_hash == qr_code_hash)
        .first()
    )
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Product not found"
        )

    return product


@router.put("/{product_id}", response_model=ProductSchema)
async def update_product(
    product_id: int,
    product_in: ProductUpdate,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> Any:
    """Updating a product (manufacturers only)."""
    product = (
        db.query(Product)
        .filter(Product.id == product_id)
        .first()
    )
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Product not found"
        )

    if (
        current_user.role != UserRole.MANUFACTURER
        or product.manufacturer_id != current_user.id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the product manufacturer can update it",
        )
    if product.blockchain_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Blockchain-registered product metadata is immutable. Register a "
                "new product version instead of changing its signed metadata."
            ),
        )

    update_data = product_in.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(product, field, value)

    try:
        product.updated_at = datetime.utcnow()
        await publish_product_snapshot(product)
        db.commit()
        db.refresh(product)
    except Exception as exc:
        db.rollback()
        logger.exception("Could not publish updated product %s to IPFS/IPNS", product_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Product update was not saved because IPFS/IPNS publication failed: {exc}",
        ) from exc

    return product


@router.delete("/{product_id}")
async def delete_product(
    product_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> Any:
    """Delete a product (manufacturers only)."""
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Product not found"
        )

    if (
        current_user.role != UserRole.MANUFACTURER
        or product.manufacturer_id != current_user.id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the product manufacturer can delete it",
        )
    if product.blockchain_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Blockchain-registered product state is managed by the contract "
                "and cannot be changed through this legacy endpoint."
            ),
        )

    # Soft delete by setting is_active to False
    product.is_active = False
    try:
        product.updated_at = datetime.utcnow()
        await publish_product_snapshot(product)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception("Could not publish product deletion %s to IPFS/IPNS", product_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Product was not deleted because IPFS/IPNS publication failed: {exc}",
        ) from exc

    return {"message": "Product deleted successfully"}


@router.post("/{product_id}/qr-code")
async def generate_qr_code(
    product_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> Any:
    """Generate QR code for a product."""
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Product not found"
        )

    if (
        current_user.role != UserRole.MANUFACTURER
        or product.manufacturer_id != current_user.id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the product manufacturer can generate QR codes",
        )
    if product.blockchain_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This QR payload is cryptographically bound to its blockchain "
                "registration and cannot be regenerated."
            ),
        )

    try:
        product_data = {
            "id": product.id,
            "product_name": product.product_name,
            "batch_number": product.batch_number,
            "manufacturing_date": str(product.manufacturing_date),
            "created_at": str(product.created_at),
        }

        _, qr_hash, qr_data, secure_url = (
            await qr_service.create_product_qr_code(
                product_data, qr_code_hash=product.qr_code_hash
            )
        )

        product.qr_code_path = secure_url
        product.updated_at = datetime.utcnow()
        await publish_product_snapshot(product)
        db.commit()
        db.refresh(product)

        return {
            "qr_code_path": secure_url,
            "qr_code_url": secure_url,
            "qr_hash": qr_hash,
            "qr_data": qr_data,
        }

    except Exception as e:
        db.rollback()
        logger.exception("Could not publish QR update for product %s", product_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"QR code update was not saved because IPFS/IPNS publication failed: {e}",
        )


@router.get("/{product_id}/ipfs-data")
async def get_product_ipfs_data(
    product_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> Any:
    """Get product data from IPFS storage."""
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Product not found"
        )

    if not product.ipfs_hash and not product.ipns_name:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Product data not stored in IPFS"
        )

    try:
        ipfs_service = IPFSService()
        ipfs_result = await retrieve_product_snapshot(product)
        
        if ipfs_result.get("success"):
            return {
                "product_id": product_id,
                "ipfs_hash": ipfs_result.get("ipfs_hash", product.ipfs_hash),
                "ipfs_url": ipfs_service.get_public_url(
                    ipfs_result.get("ipfs_hash", product.ipfs_hash)
                ),
                "ipns_name": product.ipns_name,
                "ipns_url": (
                    f"https://ipfs.io/ipns/{product.ipns_name}"
                    if product.ipns_name
                    else None
                ),
                "product_data": ipfs_result.get("product_data"),
                "metadata": ipfs_result.get("metadata"),
                "retrieved_at": datetime.utcnow().isoformat() + "Z"
            }
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to retrieve IPFS data: {ipfs_result.get('error')}"
            )
            
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error retrieving IPFS data: {str(e)}"
        )


@router.get("/{product_id}/swarm-data")
async def get_product_swarm_data(
    product_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> Any:
    """Get product data from Swarm storage (legacy endpoint)."""
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Product not found"
        )

    if not product.swarm_hash:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Product data not stored in Swarm"
        )

    try:
        from app.services.swarm_service import SwarmService
        swarm_service = SwarmService()
        swarm_result = await swarm_service.retrieve_product_data(product.swarm_hash)
        
        if swarm_result.get("success"):
            return {
                "product_id": product_id,
                "swarm_hash": product.swarm_hash,
                "swarm_url": product.swarm_url,
                "product_data": swarm_result.get("product_data"),
                "metadata": swarm_result.get("metadata"),
                "retrieved_at": datetime.utcnow().isoformat() + "Z"
            }
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to retrieve Swarm data: {swarm_result.get('error')}"
            )
            
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error retrieving Swarm data: {str(e)}"
        )
