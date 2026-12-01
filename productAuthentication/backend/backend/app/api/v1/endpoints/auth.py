import secrets
from datetime import timedelta
from typing import Any
from datetime import datetime, timezone

from eth_account import Account
from eth_account.messages import encode_defunct
from eth_keys.exceptions import BadSignature
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from fastapi.security import HTTPAuthorizationCredentials
from jose import jwt
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func
from sqlalchemy.orm import Session
from web3 import Web3

from app.chain_client import ChainClient
from app.core.config import settings
from app.core.database import get_db
from app.core.security import (
    authenticate_user,
    create_access_token,
    get_current_active_user,
    get_password_hash,
    security,
)
from app.models.user import User, UserRole
from app.schemas.user import User as UserSchema, UserCreate
from app.schemas.token import Token

router = APIRouter()
WALLET_CHALLENGE_TTL_SECONDS = 300
MAX_PENDING_WALLET_CHALLENGES = 1000
_wallet_challenges: dict[str, tuple[str, int, int, str]] = {}


class WalletChallengeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str = Field(pattern=r"^0x[a-fA-F0-9]{40}$")


class WalletLoginRequest(WalletChallengeRequest):
    signature: str = Field(pattern=r"^0x(?:[a-fA-F0-9]{2}){65}$")


def _checksum_wallet(address: str) -> str:
    try:
        return Web3.to_checksum_address(address)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Wallet address is invalid",
        ) from exc


def _new_wallet_challenge(address: str, chain: ChainClient, now: int) -> str:
    for key, (_, expires_at, _, _) in list(_wallet_challenges.items()):
        if expires_at < now:
            del _wallet_challenges[key]
    if len(_wallet_challenges) >= MAX_PENDING_WALLET_CHALLENGES:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Wallet sign-in is temporarily busy; try again shortly",
        )

    nonce = secrets.token_urlsafe(32)
    issued_at = datetime.fromtimestamp(now, timezone.utc).isoformat()
    expires_at = now + WALLET_CHALLENGE_TTL_SECONDS
    message = (
        "AntiCounterfeit Wallet Sign-In\n"
        "Sign this one-time message to prove control of your wallet. "
        "This request will not submit a blockchain transaction.\n"
        f"Address: {address}\n"
        f"Chain ID: {chain.chain_id}\n"
        f"Contract: {chain.contract_address}\n"
        f"Nonce: {nonce}\n"
        f"Issued At: {issued_at}\n"
        f"Expiration Time: {datetime.fromtimestamp(expires_at, timezone.utc).isoformat()}"
    )
    _wallet_challenges[address.lower()] = (
        message, expires_at, chain.chain_id, chain.contract_address.lower()
    )
    return message


def _wallet_user(address: str, role: str, db: Session) -> User:
    normalized = address.lower()
    user = (
        db.query(User)
        .filter(func.lower(User.wallet_address) == normalized)
        .first()
    )
    user_role = UserRole(role)
    if user is None:
        wallet_id = normalized.removeprefix("0x")
        user = User(
            email=f"wallet-{wallet_id}@wallet.productauthentication.invalid",
            hashed_password=get_password_hash(secrets.token_urlsafe(32)),
            full_name=f"{role.title()} {address[:10]}",
            role=user_role,
            wallet_address=address,
            is_active=True,
        )
        db.add(user)
    else:
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This user account is inactive",
            )
        user.role = user_role
        user.wallet_address = address
    db.commit()
    db.refresh(user)
    return user


@router.post("/wallet/challenge")
async def wallet_sign_in_challenge(
    request: WalletChallengeRequest,
) -> dict[str, str]:
    address = _checksum_wallet(request.address)
    try:
        chain = ChainClient.connect()
    except (ConnectionError, OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not connect to the configured blockchain",
        ) from exc
    return {"message": _new_wallet_challenge(address, chain, int(datetime.now(timezone.utc).timestamp()))}


@router.post("/wallet/login", response_model=Token)
async def wallet_sign_in(
    request: WalletLoginRequest,
    db: Session = Depends(get_db),
) -> Any:
    address = _checksum_wallet(request.address)
    challenge = _wallet_challenges.pop(address.lower(), None)
    now = int(datetime.now(timezone.utc).timestamp())
    if challenge is None or now > challenge[1]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Wallet sign-in request is missing or expired; request a new one",
        )
    try:
        recovered = Account.recover_message(
            encode_defunct(text=challenge[0]),
            signature=bytes.fromhex(request.signature[2:]),
        )
    except (BadSignature, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Wallet signature is invalid",
        ) from exc
    if recovered.lower() != address.lower():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Wallet signature does not match the requested address",
        )

    try:
        chain = ChainClient.connect()
        if (
            chain.chain_id != challenge[2]
            or chain.contract_address.lower() != challenge[3]
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Blockchain changed during sign-in; request a new challenge",
            )
        role = chain.wallet_role(address)
    except (ConnectionError, OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify wallet permissions on the blockchain",
        ) from exc
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Wallet is not an active manufacturer or contract certifier",
        )

    user = _wallet_user(address, role, db)
    access_token = create_access_token(
        data={
            "sub": user.email,
            "wallet": address,
            "chain_id": chain.chain_id,
            "contract": chain.contract_address,
        },
        expires_delta=timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    )
    return {"access_token": access_token, "token_type": "bearer"}


@router.post("/login", response_model=Token)
async def login_for_access_token(
    form_data: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)
) -> Any:
    """Logging in  to get access token."""
    user = authenticate_user(db, form_data.username, form_data.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Inactive user"
        )
    if user.role in (UserRole.ADMIN, UserRole.CERTIFIER, UserRole.MANUFACTURER):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrators, certifiers and manufacturers must sign in with their wallet",
        )

    access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": user.email}, expires_delta=access_token_expires
    )

    return {"access_token": access_token, "token_type": "bearer"}


@router.post("/register", response_model=UserSchema)
async def register_user(user_in: UserCreate, db: Session = Depends(get_db)) -> Any:
    """Register a new user."""
    if user_in.role in (UserRole.ADMIN, UserRole.CERTIFIER, UserRole.MANUFACTURER):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrators, certifiers and manufacturers must sign in with an authorized wallet",
        )
    # Checking if user already exists
    user = db.query(User).filter(User.email == user_in.email).first()
    if user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User with this email already exists",
        )

    # Creating new user
    hashed_password = get_password_hash(user_in.password)
    db_user = User(
        email=user_in.email,
        hashed_password=hashed_password,
        full_name=user_in.full_name,
        role=user_in.role,
        wallet_address=user_in.wallet_address,
    )

    db.add(db_user)
    db.commit()
    db.refresh(db_user)

    return db_user


@router.get("/me", response_model=UserSchema)
async def read_users_me(current_user: User = Depends(get_current_active_user)) -> Any:
    """Get current user information."""
    return current_user


@router.post("/refresh", response_model=Token)
async def refresh_access_token(
    current_user: User = Depends(get_current_active_user),
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> Any:
    """Refresh access token."""
    access_token_expires = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = jwt.decode(
        credentials.credentials, settings.SECRET_KEY, algorithms=[settings.ALGORITHM]
    )
    data = {"sub": current_user.email}
    for key in ("wallet", "chain_id", "contract"):
        if key in payload:
            data[key] = payload[key]
    access_token = create_access_token(data=data, expires_delta=access_token_expires)

    return {"access_token": access_token, "token_type": "bearer"}
