import hashlib
import json

import pytest
from eth_account import Account
from eth_account.messages import encode_typed_data
from pydantic import ValidationError

from app.crypto import aead, binding
from app.crypto.eip712 import recover, sign
from app.crypto.keys import LocalKeyWrapper
from app.ipfs_client import digest32_to_cid, parse_object
from app.registration import RegistrationService, prepare_registration
from app.core.config import Settings


PUBLIC = {
    "productName": "Example product",
    "category": "electronics",
    "batchNumber": "LOT-1",
    "manufacturingDate": 1_800_000_000,
}
CONFIDENTIAL = {
    "productDescription": "private description",
    "supplierInfo": "confidential supplier",
}


class FakeIPFS:
    def __init__(self):
        self.objects = {}

    async def put(self, data):
        cid = digest32_to_cid(hashlib.sha256(data).digest())
        self.objects[cid] = data
        return cid


class FakeChain:
    chain_id = 31337
    contract_address = "0x" + "12" * 20

    def __init__(self):
        self.transaction_count = 0
        self.submitted = []

    def next_product_id(self):
        return 9

    def nonce(self, manufacturer):
        return 3

    def eip712_domain(self):
        return {
            "name": "AntiCounterfeit",
            "version": "1",
            "chainId": self.chain_id,
            "verifyingContract": self.contract_address,
        }

    def ensure_manufacturer_role(self, manufacturer):
        return None

    def submit_registration(self, **kwargs):
        self.transaction_count += 1
        self.submitted.append(kwargs)
        return {"transactionHash": "0x" + "ab" * 32, "blockNumber": 100}

    def registration_transaction(self, **kwargs):
        self.prepared_transaction = kwargs
        return {"from": kwargs["manufacturer"], "to": self.contract_address, "data": "0x12", "chainId": self.chain_id}

    def confirm_registration_transaction(self, **kwargs):
        self.confirmed_transaction = kwargs
        return {"transactionHash": kwargs["transaction_hash"], "blockNumber": 100}


def wrapper():
    return LocalKeyWrapper(b"\x91" * 32)


@pytest.mark.asyncio
async def test_prepare_registration_excludes_confidential_fields_from_public_bytes():
    account = Account.create()
    kek = wrapper()
    ipfs = FakeIPFS()
    prepared = await prepare_registration(
        PUBLIC,
        CONFIDENTIAL,
        12,
        account.address,
        kek,
        FakeChain(),
        ipfs,
        now=1_900_000_000,
    )

    public_bytes, encrypted_blob, wrapped_dek = parse_object(
        ipfs.objects[prepared.cid]
    )
    assert json.loads(public_bytes) == PUBLIC
    assert b"private description" not in public_bytes
    assert b"confidential supplier" not in public_bytes
    assert encrypted_blob
    assert wrapped_dek
    plaintext = aead.decrypt(
        kek.unwrap(wrapped_dek),
        encrypted_blob,
        aead.build_aad(prepared.product_id, account.address, FakeChain.chain_id),
    )
    assert json.loads(plaintext) == CONFIDENTIAL


@pytest.mark.asyncio
async def test_prepare_registration_returns_domain_separated_typed_data():
    account = Account.create()
    prepared = await prepare_registration(
        PUBLIC,
        {},
        12,
        account.address,
        wrapper(),
        FakeChain(),
        FakeIPFS(),
        now=1_900_000_000,
    )

    data = prepared.typed_data()
    assert data["domain"]["chainId"] == 31337
    assert data["message"]["manufacturer"] == account.address
    assert data["message"]["productId"] == "9"
    assert data["message"]["nonce"] == "3"
    assert data["message"]["deadline"] == "1900000600"
    assert data["message"]["batchNo"] == str(prepared.batch_no)
    assert prepared.batch_no > 2**53
    signature = Account.sign_message(
        encode_typed_data(full_message=json.loads(json.dumps(data))),
        account.key,
    ).signature
    assert recover(data["domain"], data["message"], signature) == account.address
    assert binding.decode_id_code(binding.encode_id_code(prepared.product_id)) == prepared.product_id
    assert binding.decode_secret_code(binding.encode_secret_code(prepared.secret)) == prepared.secret
    assert len(signature) == 65


@pytest.mark.asyncio
async def test_prepared_registration_typed_data_can_be_refreshed_by_its_manufacturer():
    account = Account.create()
    service = RegistrationService(FakeChain(), FakeIPFS(), wrapper(), "relayer-key")
    prep_id, prepared = await service.prepare(
        PUBLIC, {}, 12, account.address, now=1_900_000_000
    )

    refreshed = service.prepared_typed_data(
        prep_id,
        account.address,
        now=1_900_000_100,
    )

    assert refreshed["typedData"] == prepared.typed_data()
    with pytest.raises(ValueError, match="belongs to another manufacturer"):
        service.prepared_typed_data(
            prep_id,
            Account.create().address,
            now=1_900_000_100,
        )


@pytest.mark.asyncio
async def test_registration_service_returns_qr_only_after_relayer_submission():
    account = Account.create()
    chain = FakeChain()
    service = RegistrationService(chain, FakeIPFS(), wrapper(), "relayer-key")
    prep_id, prepared = await service.prepare(
        PUBLIC, CONFIDENTIAL, 12, account.address, now=1_900_000_000
    )
    signature = sign(account.key.hex(), prepared.domain, prepared.message())
    expected_secret = prepared.secret

    result = service.submit(prep_id, signature, now=1_900_000_100)

    assert result["productId"] == 9
    assert result["transaction"]["blockNumber"] == 100
    assert binding.decode_id_code(result["qrIdCode"]) == 9
    assert binding.decode_secret_code(result["qrSecretCode"]) == expected_secret
    assert chain.transaction_count == 1
    assert prep_id not in service._prepared
    assert prepared.secret == b""


@pytest.mark.asyncio
async def test_invalid_signature_never_submits_registration_or_returns_qr():
    manufacturer = Account.create()
    attacker = Account.create()
    chain = FakeChain()
    service = RegistrationService(chain, FakeIPFS(), wrapper(), "relayer-key")
    prep_id, prepared = await service.prepare(
        PUBLIC, CONFIDENTIAL, 12, manufacturer.address, now=1_900_000_000
    )
    forged_signature = sign(
        attacker.key.hex(), prepared.domain, prepared.message()
    )

    with pytest.raises(ValueError, match="does not match manufacturer"):
        service.submit(prep_id, forged_signature, now=1_900_000_100)

    assert chain.transaction_count == 0
    assert prep_id in service._prepared


@pytest.mark.asyncio
async def test_wallet_registration_requires_manufacturer_signature_and_confirmed_transaction():
    manufacturer = Account.create()
    attacker = Account.create()
    chain = FakeChain()
    service = RegistrationService(chain, FakeIPFS(), wrapper(), None)
    prep_id, prepared = await service.prepare(PUBLIC, {}, 1, manufacturer.address, now=100)
    signature = sign(manufacturer.key.hex(), prepared.domain, prepared.message())
    forged = sign(attacker.key.hex(), prepared.domain, prepared.message())
    with pytest.raises(ValueError, match="does not match manufacturer"):
        service.wallet_transaction(prep_id, forged, manufacturer.address, now=101)
    transaction = service.wallet_transaction(prep_id, signature, manufacturer.address, now=101)
    assert transaction["from"] == manufacturer.address
    result = service.submit(
        prep_id, signature, now=701, expected_manufacturer=manufacturer.address,
        transaction_hash="0x" + "ab" * 32,
    )
    assert result["transaction"]["transactionHash"] == "0x" + "ab" * 32
    assert chain.confirmed_transaction["manufacturer"] == manufacturer.address
    assert chain.transaction_count == 0


@pytest.mark.asyncio
async def test_registration_preparation_rejects_unknown_or_missing_fields():
    chain = FakeChain()
    account = Account.create()
    with pytest.raises(ValueError, match="Unsupported product fields"):
        await prepare_registration(
            {**PUBLIC, "unexpected": "value"},
            {},
            1,
            account.address,
            wrapper(),
            chain,
            FakeIPFS(),
            now=100,
        )
    with pytest.raises(ValueError, match="Missing required public fields"):
        await prepare_registration(
            {"productName": "incomplete"},
            {},
            1,
            account.address,
            wrapper(),
            chain,
            FakeIPFS(),
            now=100,
        )


@pytest.mark.asyncio
async def test_registration_preparation_rejects_invalid_size_and_expired_submit():
    chain = FakeChain()
    account = Account.create()
    with pytest.raises(ValueError, match="positive"):
        await prepare_registration(
            PUBLIC,
            {},
            0,
            account.address,
            wrapper(),
            chain,
            FakeIPFS(),
            now=100,
        )

    service = RegistrationService(chain, FakeIPFS(), wrapper(), "relayer-key")
    prep_id, _ = await service.prepare(PUBLIC, {}, 10, account.address, now=100)
    with pytest.raises(ValueError, match="missing or expired"):
        service.submit(prep_id, b"\x00" * 65, now=701)
    assert prep_id not in service._prepared


def test_production_settings_reject_the_development_key_wrapper():
    with pytest.raises(ValidationError, match="LocalKeyWrapper is development-only"):
        Settings(
            APP_ENV="production",
            KEY_WRAPPER_BACKEND="local",
            CLOUDINARY_CLOUD_NAME="test",
            CLOUDINARY_API_KEY="test",
            CLOUDINARY_API_SECRET="test",
        )
