import pytest
from eth_account import Account
from eth_account.messages import encode_defunct
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.endpoints import auth, blockchain, users
from app.chain_client import ChainClient
from app.core.database import Base, get_db
from app.models.user import User, UserRole


class FakeChain:
    chain_id = 1337
    contract_address = "0x" + "12" * 20

    def __init__(self):
        self.roles = {}

    def wallet_role(self, address):
        return self.roles.get(address.lower())


@pytest.fixture
def wallet_app(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    chain = FakeChain()
    monkeypatch.setattr(ChainClient, "connect", lambda: chain)
    auth._wallet_challenges.clear()
    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(blockchain.router, prefix="/blockchain")
    app.include_router(users.router, prefix="/users")
    app.dependency_overrides[get_db] = lambda: session
    with TestClient(app) as client:
        yield client, chain, session
    session.close()
    engine.dispose()
    auth._wallet_challenges.clear()


def sign_in(client, account):
    challenge = client.post("/wallet/challenge", json={"address": account.address})
    assert challenge.status_code == 200
    signature = Account.sign_message(
        encode_defunct(text=challenge.json()["message"]), account.key
    ).signature.to_0x_hex()
    return client.post(
        "/wallet/login", json={"address": account.address, "signature": signature}
    ), signature


def test_wallet_sign_in_requires_signature_and_active_chain_role(wallet_app):
    client, chain, _ = wallet_app
    account = Account.create()
    chain.roles[account.address.lower()] = "manufacturer"
    response, signature = sign_in(client, account)
    assert response.status_code == 200
    token = response.json()["access_token"]
    profile = client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert profile.status_code == 200
    assert profile.json()["wallet_address"] == account.address
    assert profile.json()["role"] == "manufacturer"

    replay = client.post(
        "/wallet/login", json={"address": account.address, "signature": signature}
    )
    assert replay.status_code == 401
    chain.roles.clear()
    assert client.get("/me", headers={"Authorization": f"Bearer {token}"}).status_code == 403
    denied, _ = sign_in(client, account)
    assert denied.status_code == 403


def test_wallet_signature_cannot_be_forged_and_contract_change_invalidates_challenge(wallet_app):
    client, chain, _ = wallet_app
    account = Account.create()
    attacker = Account.create()
    chain.roles[account.address.lower()] = "admin"
    challenge = client.post("/wallet/challenge", json={"address": account.address}).json()
    signature = Account.sign_message(
        encode_defunct(text=challenge["message"]), attacker.key
    ).signature.to_0x_hex()
    assert client.post(
        "/wallet/login", json={"address": account.address, "signature": signature}
    ).status_code == 401

    client.post("/wallet/challenge", json={"address": account.address})
    assert client.post(
        "/wallet/login",
        json={"address": account.address, "signature": "0x" + "00" * 65},
    ).status_code == 401

    challenge = client.post("/wallet/challenge", json={"address": account.address}).json()
    signature = Account.sign_message(
        encode_defunct(text=challenge["message"]), account.key
    ).signature.to_0x_hex()
    chain.contract_address = "0x" + "34" * 20
    assert client.post(
        "/wallet/login", json={"address": account.address, "signature": signature}
    ).status_code == 401


def test_password_cannot_authenticate_claimed_privileged_wallet(wallet_app):
    client, chain, session = wallet_app
    account = Account.create()
    session.add(User(
        email="claimed@example.com",
        full_name="Claimed",
        hashed_password=auth.get_password_hash("password"),
        role=UserRole.MANUFACTURER,
        wallet_address=account.address,
        is_active=True,
    ))
    session.commit()
    chain.roles[account.address.lower()] = "admin"
    response, _ = sign_in(client, account)
    assert response.status_code == 200
    assert client.post(
        "/login", data={"username": "claimed@example.com", "password": "password"}
    ).status_code == 403


def test_rotated_certifier_can_manage_manufacturers_but_not_users(wallet_app):
    client, chain, _ = wallet_app
    certifier = Account.create()
    manufacturer = Account.create()
    chain.roles[certifier.address.lower()] = "certifier"

    class Call:
        def _encode_transaction_data(self):
            return "0x1234"

    class Functions:
        def registerManufacturer(self, address, cert_hash):
            assert address == manufacturer.address
            assert cert_hash == b"\x01" * 32
            return Call()

    chain.contract = type("Contract", (), {"functions": Functions()})()
    response, _ = sign_in(client, certifier)
    assert response.status_code == 200
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    assert client.get("/me", headers=headers).json()["role"] == "certifier"
    tx = client.post(
        "/blockchain/manufacturers/transaction", headers=headers,
        json={"action": "register", "address": manufacturer.address, "certHash": "0x" + "01" * 32},
    )
    assert tx.status_code == 200
    assert tx.json()["from"] == certifier.address
    assert client.get("/users/", headers=headers).status_code == 403
    chain.roles.clear()
    assert client.get("/me", headers=headers).status_code == 403


def test_certifier_cannot_self_register_or_use_password(wallet_app):
    client, chain, session = wallet_app
    account = Account.create()
    response = client.post("/register", json={
        "email": "certifier@example.com", "full_name": "Certifier",
        "role": "certifier", "password": "password",
    })
    assert response.status_code == 403
    session.add(User(
        email="certifier@example.com", full_name="Certifier",
        hashed_password=auth.get_password_hash("password"), role=UserRole.CERTIFIER,
        wallet_address=account.address, is_active=True,
    ))
    session.commit()
    chain.roles[account.address.lower()] = "certifier"
    assert client.post(
        "/login", data={"username": "certifier@example.com", "password": "password"}
    ).status_code == 403
