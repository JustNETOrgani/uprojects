import base64
import binascii
import asyncio
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.chain_client import (
    ChainClient,
    ManufacturerRoleRequiredError,
)
from web3.exceptions import ContractLogicError
from app.core.database import get_db
from app.core.config import settings
from app.core.security import get_current_active_user
from app.crypto.keys import LocalKeyWrapper
from app.ipfs_client import FetchStatus, IPFSClient
from app.models.product import Product
from app.models.user import User, UserRole
from app.registration import RegistrationService
from app.schemas.product import Product as ProductSchema
from app.services.qr_service import QRService
from datetime import datetime
import hashlib
import logging
from pathlib import Path

router = APIRouter()
logger = logging.getLogger(__name__)
_registration_service: RegistrationService | None = None
_registration_service_lock = asyncio.Lock()
qr_service = QRService()


class PrepareRegistrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    public: dict[str, Any]
    confidential: dict[str, Any] = Field(default_factory=dict)
    batchSize: int = Field(gt=0)


class SubmitRegistrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prepId: str = Field(min_length=16, max_length=128)
    signature: str = Field(pattern=r"^0x(?:[0-9a-fA-F]{2}){65}$")
    transactionHash: str = Field(pattern=r"^0x[0-9a-fA-F]{64}$")


class RegistrationTransactionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prepId: str = Field(min_length=16, max_length=128)
    signature: str = Field(pattern=r"^0x(?:[0-9a-fA-F]{2}){65}$")


async def _get_registration_service() -> RegistrationService:
    global _registration_service
    if _registration_service is not None:
        return _registration_service
    async with _registration_service_lock:
        if _registration_service is not None:
            return _registration_service
        if settings.KEY_WRAPPER_BACKEND.lower() != "local":
            raise HTTPException(
                status_code=status.HTTP_501_NOT_IMPLEMENTED,
                detail="The configured production key-wrapper provider is not installed",
            )
        if not settings.LOCAL_KEK_B64:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Local development key wrapper is not configured",
            )
        try:
            kek_bytes = base64.b64decode(settings.LOCAL_KEK_B64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Local development key wrapper configuration is invalid",
            ) from exc
        if len(kek_bytes) != 32:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Local development KEK must decode to exactly 32 bytes",
            )

        chain = ChainClient.connect()
        _registration_service = RegistrationService(
            chain=chain,
            ipfs=IPFSClient(),
            kek=LocalKeyWrapper(kek_bytes),
            relayer_private_key=settings.RELAYER_PRIVATE_KEY,
        )
        return _registration_service


def _require_manufacturer(user: User) -> str:
    if user.role != UserRole.MANUFACTURER or not user.wallet_address:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="An authenticated manufacturer wallet is required",
        )
    return user.wallet_address


def _detach_stale_blockchain_links(
    products: list[Product],
    current_product: Product | None,
) -> int:
    detached = 0
    for product in products:
        if current_product is not None and product.id == current_product.id:
            continue
        product.blockchain_id = None
        detached += 1
    return detached


@router.get("/object/{product_id}")
async def archive_registered_object(
    product_id: int,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> Response:
    manufacturer = _require_manufacturer(current_user)
    product = db.query(Product).filter(
        Product.blockchain_id == product_id,
        Product.manufacturer_id == current_user.id,
    ).first()
    if product is None:
        raise HTTPException(status_code=404, detail="Registered product not found")
    service = await _get_registration_service()
    record = service.chain.product_record(product_id)
    if record is None or record.manufacturer.lower() != manufacturer.lower():
        raise HTTPException(status_code=409, detail="Product does not match the current blockchain")
    result = await service.ipfs.fetch_verified(record.ipfs_digest)
    if result.status != FetchStatus.OK or result.data is None:
        raise HTTPException(status_code=503, detail="Registered IPFS object is unavailable or invalid")
    return Response(
        content=result.data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{record.ipfs_digest.hex()}.bin"',
        },
    )


@router.post("/prepare")
async def prepare_registration(
    request: PrepareRegistrationRequest,
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    manufacturer = _require_manufacturer(current_user)
    service = await _get_registration_service()
    now = int(time.time())
    try:
        prep_id, prepared = await service.prepare(
            request.public,
            request.confidential,
            request.batchSize,
            manufacturer,
            now=now,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    service.discard_expired(now)
    return {
        "prepId": prep_id,
        "typedData": prepared.typed_data(),
        "ipfsDigest": "0x" + prepared.ipfs_digest.hex(),
        "deadline": prepared.deadline,
    }


@router.post("/prepare/{prep_id}/typed-data")
async def refresh_prepared_registration_typed_data(
    prep_id: str,
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    manufacturer = _require_manufacturer(current_user)
    service = await _get_registration_service()
    try:
        return {
            "prepId": prep_id,
            **service.prepared_typed_data(
                prep_id,
                manufacturer,
                now=int(time.time()),
            ),
        }
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.post("/transaction")
async def prepare_registration_transaction(
    request: RegistrationTransactionRequest,
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    manufacturer = _require_manufacturer(current_user)
    service = await _get_registration_service()
    try:
        return service.wallet_transaction(
            request.prepId, bytes.fromhex(request.signature[2:]),
            manufacturer, int(time.time()),
        )
    except ManufacturerRoleRequiredError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/submit")
async def submit_registration(
    request: SubmitRegistrationRequest,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    manufacturer = _require_manufacturer(current_user)
    service = await _get_registration_service()
    try:
        signature = bytes.fromhex(request.signature[2:])
        result = service.submit(
            request.prepId,
            signature,
            now=int(time.time()),
            expected_manufacturer=manufacturer,
            defer_finalize=True,
            transaction_hash=request.transactionHash,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except ManufacturerRoleRequiredError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except ContractLogicError as exc:
        logger.warning("The contract rejected product registration: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "The contract rejected this registration. Confirm that the "
                "manufacturer wallet is active on the contract and retry."
            ),
        ) from exc
    except Exception as exc:
        logger.exception("Could not submit product registration to the blockchain")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                "The blockchain could not complete this registration. Check the "
                "on-chain product count before retrying."
            ),
        ) from exc

    try:
        qr_hash = hashlib.sha256(
            f"{result['qrIdCode']}\n{result['qrSecretCode']}".encode("utf-8")
        ).hexdigest()
        record = service.chain.product_record(result["productId"])
        if (
            record is None
            or record.manufacturer.lower() != result["manufacturer"].lower()
            or record.ipfs_digest != bytes.fromhex(result["ipfsDigest"][2:])
            or record.signature != signature
            or record.block_number != int(result["transaction"]["blockNumber"])
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "The current blockchain does not contain this exact registration. "
                    "Start a new registration instead of retrying an old one."
                ),
            )

        product = (
            db.query(Product)
            .filter(
                Product.qr_code_hash == qr_hash,
                Product.ipfs_hash == result["cid"],
            )
            .first()
        )
        if product is not None and product.manufacturer_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A different product already uses this registration data",
            )

        blockchain_id_rows = (
            db.query(Product)
            .filter(Product.blockchain_id == result["productId"])
            .all()
        )
        detached_count = _detach_stale_blockchain_links(
            blockchain_id_rows,
            product,
        )
        if detached_count:
            logger.warning(
                "Detached %s stale database product links from reused blockchain "
                "product ID %s",
                detached_count,
                result["productId"],
            )

        if product is not None:
            product.blockchain_id = result["productId"]
        else:
            public = result["public"]
            manufacturing_date = datetime.fromisoformat(
                str(public["manufacturingDate"])
            )
            qr_path, actual_qr_hash, _ = qr_service.create_registration_qr_code(
                result["qrIdCode"], result["qrSecretCode"], result["productId"]
            )
            if actual_qr_hash != qr_hash:
                raise RuntimeError("Generated QR hash does not match its payload")
            qr_filename = Path(qr_path).name
            product = Product(
                blockchain_id=result["productId"],
                product_name=public["productName"],
                product_description=None,
                manufacturing_date=manufacturing_date,
                batch_number=public["batchNumber"],
                category=public["category"],
                qr_code_hash=qr_hash,
                qr_code_path=(
                    f"{settings.BACKEND_PUBLIC_URL.rstrip('/')}"
                    f"/static/qr_codes/{qr_filename}"
                ),
                ipfs_hash=result["cid"],
                ipfs_url=(
                    f"{settings.IPFS_PUBLIC_GATEWAY.rstrip('/')}/{result['cid']}"
                ),
                manufacturer_id=current_user.id,
                is_active=True,
            )
            db.add(product)
        db.commit()
        db.refresh(product)
        service.finalize(request.prepId)
        return {
            **ProductSchema.model_validate(product).model_dump(mode="json"),
            "qrIdCode": result["qrIdCode"],
            "qrSecretCode": result["qrSecretCode"],
            "qrSecretImage": qr_service.create_registration_qr_code(
                result["qrIdCode"], result["qrSecretCode"], result["productId"]
            )[2],
            "transaction": result["transaction"],
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("Blockchain registration succeeded but local linking failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Blockchain registration succeeded but the product record could not "
                "be saved. Retry this same signed registration to finish linking it."
            ),
        ) from exc
