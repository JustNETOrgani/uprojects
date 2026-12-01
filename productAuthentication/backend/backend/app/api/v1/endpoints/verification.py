import asyncio
import logging
import time
from dataclasses import replace
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.chain_client import ChainClient, VerificationContractUnavailableError
from app.core.config import settings
from app.ipfs_client import IPFSClient
from app.receipts import ReceiptSigner
from app.scanlog import SQLiteScanLog, to_geohash
from app.verification.pipeline import VerifyDependencies, verify
from app.verification.timing import StageTimings, TimedChain
from app.verification.types import Result

router = APIRouter()
logger = logging.getLogger(__name__)
_dependencies: VerifyDependencies | None = None
_dependencies_lock = asyncio.Lock()


class VerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    qr_id: str = Field(min_length=1, max_length=100)
    qr_secret: str | None = Field(default=None, max_length=64)
    verifier: str = Field(min_length=1, max_length=256)
    mode: Literal["full", "record-only"] = "full"
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def _require_location_for_full_mode(self) -> "VerifyRequest":
        if self.mode == "full" and (self.lat is None or self.lon is None):
            raise ValueError("lat and lon are required in full mode")
        return self


async def _get_dependencies() -> VerifyDependencies:
    global _dependencies
    if _dependencies is not None:
        return _dependencies
    async with _dependencies_lock:
        if _dependencies is not None:
            return _dependencies
        if not settings.SCANLOG_HASH_SALT:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Verification scan-log hashing is not configured",
            )
        if not settings.OPERATOR_SIGNING_PRIVATE_KEY:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Verification receipt signer is not configured",
            )
        try:
            chain = ChainClient.connect()
            scanlog = SQLiteScanLog(
                settings.SCANLOG_DB_PATH,
                hash_salt=settings.SCANLOG_HASH_SALT,
            )
            signer = ReceiptSigner(
                settings.OPERATOR_SIGNING_PRIVATE_KEY,
                chain.chain_id,
                chain.contract_address,
            )
        except (ConnectionError, OSError, ValueError, RuntimeError) as exc:
            logger.exception("Could not initialize product verification services")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Product verification services are unavailable",
            ) from exc
        _dependencies = VerifyDependencies(
            chain=chain,
            ipfs=IPFSClient(),
            scanlog=scanlog,
            receipts=signer,
        )
        return _dependencies


@router.post("/verify")
async def verify_product(
    request: VerifyRequest,
    benchmark_stage_timings: str | None = Header(
        default=None, alias="x-benchmark-stage-timings"
    ),
) -> dict[str, Any]:
    benchmark_timings_requested = benchmark_stage_timings == "1"
    if benchmark_timings_requested and (
        not settings.BENCHMARK_STAGE_TIMINGS
        or settings.APP_ENV.lower() != "development"
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Benchmark stage timings are disabled outside development",
        )

    geo = ""
    if request.mode == "full":
        try:
            geo = to_geohash(request.lat, request.lon, precision=5)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Invalid verification coordinates",
            ) from exc

    deps = await _get_dependencies()
    timings = StageTimings() if benchmark_timings_requested else None
    if timings is not None:
        deps = replace(
            deps,
            chain=TimedChain(deps.chain, timings),
            stage_recorder=timings,
        )
    try:
        outcome = await verify(
            qr=request.qr_id,
            verifier=request.verifier,
            geo=geo,
            now=int(time.time()),
            deps=deps,
            mode=request.mode,
            qr_secret=(
                request.qr_secret if request.mode == "full" else None
            ),
        )
    except VerificationContractUnavailableError as exc:
        logger.exception("Could not read the deployed contract for verification")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    response = {
        "result": outcome.result.value,
        "score": outcome.score,
        "reasons": [reason.value for reason in outcome.reasons],
        "signals": outcome.signals,
        "product": outcome.public_fields,
        "receipt": outcome.receipt,
        "retryAfterSeconds": (
            settings.STORAGE_RETRY_AFTER_SECONDS
            if outcome.result == Result.INCONCLUSIVE
            else None
        ),
    }
    if timings is not None:
        response["stageTimingsMs"] = timings.as_dict()
        response["stageTimingCounts"] = timings.counts()
    return response
