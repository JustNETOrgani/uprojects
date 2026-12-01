import pytest
from eth_account import Account

from app.chain_client import ChainClient, ManufacturerRoleRequiredError
from app.core.config import settings


class FakeRegistrationCall:
    def __init__(self):
        self.transaction = None

    def build_transaction(self, transaction):
        self.transaction = dict(transaction)
        return self.transaction

    def estimate_gas(self, transaction):
        assert transaction["from"] == self.transaction["from"]
        return 100_000

    def _encode_transaction_data(self):
        return "0x1234"


class FakeRegistrationFunction:
    def __init__(self):
        self.call = FakeRegistrationCall()

    def __call__(self, *args):
        return self.call


class FakeRoleCall:
    def __init__(self, value):
        self.value = value

    def call(self):
        return self.value


class FakeContractFunctions:
    manufacturer_role = b"\x01" * 32
    admin_role = b"\x02" * 32
    certifier_role = b"\x03" * 32

    def __init__(self, contract):
        self.contract = contract

    def MANUFACTURER_ROLE(self):
        return FakeRoleCall(self.manufacturer_role)

    def ADMIN_ROLE(self):
        return FakeRoleCall(self.admin_role)

    def hasRole(self, role, account):
        account = account.lower()
        if role == self.admin_role:
            return FakeRoleCall(account == self.contract.admin.lower())
        if role == self.certifier_role:
            return FakeRoleCall(account in self.contract.certifiers)
        return FakeRoleCall(account in self.contract.manufacturers)

    def CERTIFIER_ROLE(self):
        return FakeRoleCall(self.certifier_role)

    def manufacturerStatus(self, account):
        return FakeRoleCall(1 if account.lower() in self.contract.manufacturers else 0)


class FakeEvents:
    def ProductRegistrationV2(self):
        return self

    def process_receipt(self, receipt):
        return [
            {
                "args": {
                    "productId": 1,
                    "manufacturer": receipt["manufacturer"],
                }
            }
        ]


class FakeContract:
    events = FakeEvents()

    def __init__(self, manufacturer, admin=None, manufacturers=None, certifiers=None):
        self.function = FakeRegistrationFunction()
        self.manufacturer = manufacturer
        self.admin = admin or manufacturer
        self.manufacturers = {
            account.lower() for account in (manufacturers or [])
        }
        self.certifiers = {account.lower() for account in (certifiers or [])}
        self.functions = FakeContractFunctions(self)

    def get_function_by_signature(self, signature):
        return self.function


class FakeEth:
    def __init__(self, relayer, manufacturer):
        self.accounts = [relayer]
        self.gas_price = 1
        self.manufacturer = manufacturer
        self.sent_transaction = None

    def get_transaction_count(self, address):
        return 0

    def send_transaction(self, transaction):
        self.sent_transaction = transaction
        return b"\x12" * 32

    def wait_for_transaction_receipt(self, transaction_hash, timeout):
        if transaction_hash == b"\x34" * 32:
            return {"status": 1, "blockNumber": 9}
        return {
            "status": 1,
            "blockNumber": 10,
            "manufacturer": self.manufacturer,
        }


class FakeWeb3:
    def __init__(self, relayer, manufacturer):
        self.eth = FakeEth(relayer, manufacturer)


def test_wallet_roles_follow_certifier_rotation_without_granting_admin():
    admin, certifier, manufacturer = (Account.create().address for _ in range(3))
    client = object.__new__(ChainClient)
    client.contract = FakeContract(
        manufacturer, admin=admin, manufacturers=[manufacturer],
        certifiers=[admin, certifier],
    )
    assert client.wallet_role(admin) == "admin"
    assert client.wallet_role(certifier) == "certifier"
    assert client.wallet_role(manufacturer) == "manufacturer"
    client.contract.certifiers.remove(certifier.lower())
    assert client.wallet_role(certifier) is None


def test_local_development_registration_uses_unlocked_rpc_account(monkeypatch):
    manufacturer = Account.create().address
    relayer = Account.create().address
    client = object.__new__(ChainClient)
    client.web3 = FakeWeb3(relayer, manufacturer)
    client.contract = FakeContract(
        manufacturer,
        admin=relayer,
        manufacturers=[manufacturer],
    )
    client.chain_id = 31337
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "ETHEREUM_NETWORK", "localhost")

    result = client.submit_registration(
        product_id=1,
        ipfs_digest=b"\x01" * 32,
        metadata_hash=b"\x02" * 32,
        commit=b"\x03" * 32,
        manufacturer=manufacturer,
        batch_no=1,
        batch_size=1,
        nonce=0,
        deadline=100,
        signature=b"\x04" * 65,
        relayer_private_key=None,
    )

    assert client.web3.eth.sent_transaction["from"] == relayer
    assert manufacturer.lower() in client.contract.manufacturers
    assert result["blockNumber"] == 10
    assert result["transactionHash"] == "0x" + "12" * 32


@pytest.mark.parametrize("mismatch", [None, "sender", "destination", "data", "reverted"])
def test_manufacturer_transaction_confirmation_rejects_mismatches(mismatch):
    manufacturer = Account.create().address
    contract_address = Account.create().address
    client = object.__new__(ChainClient)
    client.contract_address = contract_address
    client.chain_id = 31337
    client.web3 = FakeWeb3(Account.create().address, manufacturer)
    client.contract = FakeContract(manufacturer, manufacturers=[manufacturer])
    tx = {"from": manufacturer, "to": contract_address, "input": b"\x12\x34"}
    receipt = {"status": 1, "blockNumber": 10, "manufacturer": manufacturer}
    if mismatch == "sender":
        tx["from"] = Account.create().address
    elif mismatch == "destination":
        tx["to"] = Account.create().address
    elif mismatch == "data":
        tx["input"] = b"\x56\x78"
    elif mismatch == "reverted":
        receipt["status"] = 0
    client.web3.eth.get_transaction = lambda _: tx
    client.web3.eth.get_transaction_receipt = lambda _: receipt
    args = dict(
        product_id=1, ipfs_digest=b"\x01" * 32, metadata_hash=b"\x02" * 32,
        commit=b"\x03" * 32, manufacturer=manufacturer, batch_no=1,
        batch_size=1, nonce=0, deadline=100, signature=b"\x04" * 65,
    )
    prepared = client.registration_transaction(**args)
    assert prepared["from"] == manufacturer
    if mismatch:
        with pytest.raises(ValueError, match="does not match"):
            client.confirm_registration_transaction(transaction_hash="0x" + "12" * 32, **args)
    else:
        result = client.confirm_registration_transaction(transaction_hash="0x" + "12" * 32, **args)
        assert result["blockNumber"] == 10
        assert client.web3.eth.sent_transaction is None


@pytest.mark.parametrize("app_env", ["development", "production"])
def test_missing_manufacturer_role_is_never_auto_granted(monkeypatch, app_env):
    manufacturer = Account.create().address
    relayer = Account.create().address
    client = object.__new__(ChainClient)
    client.web3 = FakeWeb3(relayer, manufacturer)
    client.contract = FakeContract(manufacturer, admin=relayer)
    monkeypatch.setattr(settings, "APP_ENV", app_env)
    monkeypatch.setattr(settings, "ETHEREUM_NETWORK", "localhost")

    with pytest.raises(ManufacturerRoleRequiredError, match="not active"):
        client.ensure_manufacturer_role(manufacturer)

    assert manufacturer.lower() not in client.contract.manufacturers


def test_unlocked_rpc_relayer_is_rejected_outside_local_development(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "ETHEREUM_NETWORK", "localhost")
    client = object.__new__(ChainClient)

    with pytest.raises(
        RuntimeError,
        match="RELAYER_PRIVATE_KEY must be configured outside local development",
    ):
        client.submit_registration(
            product_id=1,
            ipfs_digest=b"\x01" * 32,
            metadata_hash=b"\x02" * 32,
            commit=b"\x03" * 32,
            manufacturer=Account.create().address,
            batch_no=1,
            batch_size=1,
            nonce=0,
            deadline=100,
            signature=b"\x04" * 65,
            relayer_private_key=None,
        )
