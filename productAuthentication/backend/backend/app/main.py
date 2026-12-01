from fastapi import FastAPI, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer
from contextlib import asynccontextmanager
import asyncio
import logging
import uvicorn
from app.core.config import settings
from app.core.database import (
    engine,
    Base,
    ensure_product_storage_columns,
    ensure_verification_analysis_columns,
)
from app.api.v1.api import api_router
from app.core.security import get_current_user
from app.models import user, product, verification
from fastapi.staticfiles import StaticFiles
import cloudinary

# Create database tables
Base.metadata.create_all(bind=engine)
ensure_product_storage_columns(engine)
ensure_verification_analysis_columns(engine)
logger = logging.getLogger(__name__)


async def publish_scan_log_forever() -> None:
    from app.chain_client import ChainClient
    from app.ipfs_client import IPFSClient
    from app.logpub import LogPublisher
    from app.receipts import ReceiptSigner
    from app.scanlog import SQLiteScanLog

    interval = max(1, settings.SCANLOG_PUBLISH_INTERVAL_SECONDS)
    retry_delay = interval
    while True:
        try:
            if settings.SCANLOG_HASH_SALT and settings.OPERATOR_SIGNING_PRIVATE_KEY:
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
                publisher = LogPublisher(
                    scanlog=scanlog,
                    ipfs=IPFSClient(),
                    signer=signer,
                    contract_address=chain.contract_address,
                    ipns_key_name=settings.IPNS_KEY_NAME,
                    publish_lifetime=settings.IPNS_PUBLISH_LIFETIME,
                    publish_ttl=settings.IPNS_PUBLISH_TTL,
                )
                await publisher.publish_due()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Scan-log publication failed; will retry")
            await asyncio.sleep(retry_delay)
            retry_delay = min(retry_delay * 2, 3600)
            continue
        retry_delay = interval
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
    print("Starting Anti-Counterfeit Application...")
    publisher_task = asyncio.create_task(publish_scan_log_forever())
    app.state.scanlog_publisher_task = publisher_task
    yield
    publisher_task.cancel()
    try:
        await publisher_task
    except asyncio.CancelledError:
        pass
    print("Shutting down Anti-Counterfeit Application...")


app = FastAPI(
    title="Anti-Counterfeit Blockchain API",
    description="A comprehensive API for barcode-based blockchain anti-counterfeit application",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_HOSTS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if (
    settings.CLOUDINARY_CLOUD_NAME
    and settings.CLOUDINARY_API_KEY
    and settings.CLOUDINARY_API_SECRET
):
    cloudinary.config(
        cloud_name=settings.CLOUDINARY_CLOUD_NAME,
        api_key=settings.CLOUDINARY_API_KEY,
        api_secret=settings.CLOUDINARY_API_SECRET,
    )
else:
    logger.warning("Cloudinary is not configured; QR image uploads are unavailable")

# Security
security = HTTPBearer()

# Include API routes
app.include_router(api_router, prefix="/api/v1")
app.mount(
    "/static/qr_codes",
    StaticFiles(directory=settings.QR_CODE_STORAGE_PATH),
    name="qr_codes",
)


@app.get("/")
async def root():
    return {
        "message": "Anti-Counterfeit Blockchain API",
        "version": "1.0.0",
        "status": "running",
    }


@app.get("/health")
async def health_check():
    return {"status": "healthy", "timestamp": "2024-01-01T00:00:00Z"}


@app.get("/protected")
async def protected_route(current_user=Depends(get_current_user)):
    return {"message": "This is a protected route", "user": current_user.email}


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app", host="0.0.0.0", port=8000, reload=True, log_level="info"
    )
