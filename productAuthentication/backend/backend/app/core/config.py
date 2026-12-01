from pydantic import model_validator
from pydantic_settings import BaseSettings
from typing import Any, List, Optional
from dotenv import dotenv_values
import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
SMART_CONTRACTS_ENV = BACKEND_DIR.parent / "smart-contracts" / ".env"
ENV_FILE = next(
    (
        path
        for path in (BACKEND_DIR / ".env", BACKEND_DIR.parent / ".env")
        if path.is_file()
    ),
    BACKEND_DIR / ".env",
)
CONTRACT_ADDRESS_FROM_HARDHAT_ENV = dotenv_values(SMART_CONTRACTS_ENV).get(
    "CONTRACT_ADDRESS"
)
CONTRACT_ADDRESS_FROM_BACKEND_ENV = dotenv_values(ENV_FILE).get("CONTRACT_ADDRESS")

# Product document field classification. Extension fields remain optional until
# the current product form and contract schema support them.
PUBLIC_FIELDS = (
    "productName",
    "category",
    "batchNumber",
    "manufacturingDate",
)
CONFIDENTIAL_FIELDS = (
    "productDescription",
    "supplierInfo",
    "productionFacility",
    "qualityCertificates",
    "internalLotSerial",
    "wholesalePrice",
)

# Fixed design constants. These are not learned or calibrated from data.
PENALTY = {
    "dup_major": 50,
    "geo_minor": 20,
    "geo_major": 50,
    "burst": 30,
    "date_future": 50,
    "date_recent": 20,
    "activated": 30,
    "under_review": 50,
}
TAU_HI = 80
TAU_LO = 40
PARAMS = {"theta": 2, "window": 3600, "burst": 5, "min_age": 60}


class Settings(BaseSettings):
    # Application settings
    APP_NAME: str = "Anti-Counterfeit Blockchain API"
    VERSION: str = "1.0.0"
    DEBUG: bool = False

    # Database settings
    DATABASE_URL: str = "sqlite:///./anticounterfeit.db"

    # Security settings
    SECRET_KEY: str = "secret-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30

    # CORS settings
    ALLOWED_HOSTS: List[str] = ["*"]

    # Blockchain settings
    ETHEREUM_NETWORK: str = "localhost"  # localhost, sepolia, mainnet
    BLOCKCHAIN_RPC_URL: str = "http://host.docker.internal:8545"
    CONTRACT_ADDRESS: Optional[str] = CONTRACT_ADDRESS_FROM_HARDHAT_ENV
    INFURA_URL: Optional[str] = "https://sepolia.infura.io/v3/3fc69367be4b4c69b6eac66940180f94"
    PRIVATE_KEY: Optional[str] = None
    RELAYER_PRIVATE_KEY: Optional[str] = None
    APP_ENV: str = "development"
    KEY_WRAPPER_BACKEND: str = "local"
    LOCAL_KEK_B64: Optional[str] = None
    SCANLOG_DB_PATH: str = "./scanlog.sqlite3"
    SCANLOG_HASH_SALT: Optional[str] = None
    OPERATOR_SIGNING_PRIVATE_KEY: Optional[str] = None
    BENCHMARK_STAGE_TIMINGS: bool = False
    IPNS_KEY_NAME: str = "scanlog"
    SCANLOG_PUBLISH_INTERVAL_SECONDS: int = 300
    BACKEND_PUBLIC_URL: str = "http://localhost:8000"

    CLOUDINARY_CLOUD_NAME: Optional[str] = None
    CLOUDINARY_API_KEY: Optional[str] = None
    CLOUDINARY_API_SECRET: Optional[str] = None

    # QR Code settings
    QR_CODE_STORAGE_PATH: str = "./static/qr_codes"  # probably gonna change it

    # Redis settings
    REDIS_URL: str = "redis://localhost:6379"

    # File upload settings
    MAX_FILE_SIZE: int = 10 * 1024 * 1024  # 10MB
    UPLOAD_DIR: str = "./uploads"

    # Email settings (for notifications)
    SMTP_HOST: Optional[str] = None
    SMTP_PORT: int = 587
    SMTP_USER: Optional[str] = None
    SMTP_PASSWORD: Optional[str] = None

    # Rate limiting
    RATE_LIMIT_PER_MINUTE: int = 60

    # IPFS settings
    IPFS_GATEWAY: str = "http://127.0.0.1:5001"
    IPFS_PUBLIC_GATEWAY: str = "https://ipfs.io/ipfs/"
    PIN_NODES: List[dict[str, Any]] = []
    GATEWAYS: List[dict[str, Any]] = [
        {"url": "https://ipfs.io", "trusted": False},
        {"url": "https://dweb.link", "trusted": False},
    ]
    REPLICATION_MIN: int = 3
    FETCH_TIMEOUT_S: float = 3.0
    FETCH_RETRIES: int = 1
    FETCH_BUDGET_S: float = 2.0
    STORAGE_RETRY_AFTER_SECONDS: int = 30
    IPNS_PUBLISH_LIFETIME: str = "24h"
    IPNS_PUBLISH_TTL: str = "1h"
    
    # Swarm settings (legacy)
    SWARM_GATEWAY: str = "http://localhost:1633"
    SWARM_PUBLIC_GATEWAY: str = "https://swarm-gateways.net/bzz:/"

    class Config:
        env_file = ENV_FILE
        env_ignore_empty = True
        case_sensitive = True

    @model_validator(mode="after")
    def reject_local_key_wrapper_in_production(self):
        if (
            self.APP_ENV.lower() == "production"
            and self.KEY_WRAPPER_BACKEND.lower() == "local"
        ):
            raise ValueError(
                "LocalKeyWrapper is development-only; configure a production KMS "
                "key wrapper before starting in production."
            )
        return self

    @model_validator(mode="after")
    def validate_ipfs_settings(self):
        if self.FETCH_TIMEOUT_S <= 0 or self.FETCH_BUDGET_S <= 0 or self.FETCH_RETRIES < 0:
            raise ValueError("IPFS fetch timeouts and budget must be positive and retries non-negative")
        if self.REPLICATION_MIN < 1 or self.STORAGE_RETRY_AFTER_SECONDS < 1:
            raise ValueError("IPFS replication minimum and retry delay must be positive")
        for node in self.PIN_NODES:
            if not isinstance(node.get("url"), str) or not node["url"] or node.get("trusted") is not True:
                raise ValueError("Every PIN_NODES entry must have a URL and trusted=true")
        for gateway in self.GATEWAYS:
            if not isinstance(gateway.get("url"), str) or not gateway["url"] or gateway.get("trusted") is not False:
                raise ValueError("Every GATEWAYS entry must have a URL and trusted=false")
        return self


settings = Settings()

os.makedirs(settings.QR_CODE_STORAGE_PATH, exist_ok=True)
os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
