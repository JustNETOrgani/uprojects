from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from eth_account import Account
from hexbytes import HexBytes
from web3 import Web3
from web3.exceptions import BadFunctionCallOutput, ContractLogicError, Web3RPCError
from web3.exceptions import TransactionNotFound

from app.core.config import settings

REGISTRATION_SIGNATURE = (
    "registerProduct(uint256,bytes32,bytes32,bytes32,address,"
    "uint256,uint256,uint256,uint256,bytes)"
)
MANUFACTURER_ROLE_REQUIRED_MESSAGE = (
    "Manufacturer wallet is not active on the contract. "
    "Ask a certifier to register or reactivate the manufacturer."
)


class ManufacturerRoleRequiredError(PermissionError):
    """Raised when a manufacturer has not been authorized by the contract."""


class VerificationContractUnavailableError(RuntimeError):
    """Raised when the deployed contract cannot serve verification reads."""


def local_development_relayer_enabled() -> bool:
    return (
        settings.APP_ENV.lower() == "development"
        and settings.ETHEREUM_NETWORK.lower() == "localhost"
    )


@dataclass(frozen=True)
class ProductRecord:
    manufacturer: str
    ipfs_digest: bytes
    metadata_hash: bytes
    commit: bytes
    signature: bytes
    batch_no: int
    batch_size: int
    nonce: int
    deadline: int
    registered_at: int
    block_number: int
    state: int


class ChainClient:
    """Adapter for the guide's registration and verification contract interface."""

    def __init__(
        self,
        web3: Web3,
        contract: Any,
        contract_address: str,
    ) -> None:
        self.web3 = web3
        self.contract = contract
        self.contract_address = Web3.to_checksum_address(contract_address)
        self.chain_id = int(web3.eth.chain_id)
        self._validate_interface()

    @classmethod
    def connect(cls) -> "ChainClient":
        if not settings.CONTRACT_ADDRESS:
            raise ValueError("CONTRACT_ADDRESS is not configured")
        if settings.ETHEREUM_NETWORK == "localhost":
            rpc_url = settings.BLOCKCHAIN_RPC_URL
        elif settings.ETHEREUM_NETWORK == "sepolia":
            if not settings.INFURA_URL:
                raise ValueError("INFURA_URL is required for Sepolia")
            rpc_url = settings.INFURA_URL
        else:
            raise ValueError(f"Unsupported network: {settings.ETHEREUM_NETWORK}")

        web3 = Web3(Web3.HTTPProvider(rpc_url))
        contract_address = Web3.to_checksum_address(settings.CONTRACT_ADDRESS)
        if not web3.is_connected():
            raise ConnectionError(f"Could not connect to blockchain RPC at {rpc_url}")
        if not web3.eth.get_code(contract_address):
            raise ValueError(
                f"No contract is deployed at {contract_address} on chain "
                f"{web3.eth.chain_id}"
            )

        artifact_path = (
            Path(__file__).resolve().parents[2]
            / "smart-contracts"
            / "artifacts"
            / "contracts"
            / "AntiCounterfeit.sol"
            / "AntiCounterfeit.json"
        )
        try:
            artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
            abi = artifact["abi"]
        except (OSError, ValueError, KeyError) as exc:
            raise RuntimeError(
                f"Could not load the compiled AntiCounterfeit ABI from {artifact_path}"
            ) from exc

        contract = web3.eth.contract(address=contract_address, abi=abi)
        return cls(web3, contract, contract_address)

    def _validate_interface(self) -> None:
        required = {
            entry.get("name")
            for entry in self.contract.abi
            if entry.get("type") == "function"
        }
        missing = {
            "nextProductId",
            "nonces",
            "manufacturerStatus",
            "isActiveManufacturerAt",
            "batchCount",
            "metadataCount",
            "getProductRecord",
            "verifyProduct",
            "MANUFACTURER_ROLE",
            "ADMIN_ROLE",
            "CERTIFIER_ROLE",
            "hasRole",
        } - required
        if missing:
            raise RuntimeError(
                "The configured contract ABI is missing required functions: "
                + ", ".join(sorted(missing))
            )
        try:
            self.contract.get_function_by_signature(REGISTRATION_SIGNATURE)
        except ValueError as exc:
            raise RuntimeError(
                "The configured contract ABI does not include EIP-712 registration"
            ) from exc
        try:
            self.contract.functions.manufacturerStatus(
                "0x0000000000000000000000000000000000000000"
            ).call()
        except (BadFunctionCallOutput, ContractLogicError, Web3RPCError) as exc:
            raise RuntimeError(
                "The deployed contract does not support manufacturer administration. "
                "Deploy the updated contract and update CONTRACT_ADDRESS."
            ) from exc

    def next_product_id(self) -> int:
        return int(self.contract.functions.nextProductId().call())

    def nonce(self, manufacturer: str) -> int:
        address = Web3.to_checksum_address(manufacturer)
        return int(self.contract.functions.nonces(address).call())

    def eip712_domain(self) -> dict[str, Any]:
        name, version, chain_id, verifying_contract = (
            self.contract.functions.eip712Domain().call()
        )
        return {
            "name": name,
            "version": version,
            "chainId": int(chain_id),
            "verifyingContract": Web3.to_checksum_address(verifying_contract),
        }

    def product_record(self, product_id: int) -> Optional[ProductRecord]:
        try:
            value = self.contract.functions.getProductRecord(product_id).call()
        except ContractLogicError:
            return None
        return self._product_record_from_value(value)

    def verification_record(self, product_id: int) -> Optional[ProductRecord]:
        try:
            value = self.contract.functions.verifyProduct(product_id).call()
        except (BadFunctionCallOutput, ContractLogicError, Web3RPCError) as exc:
            raise VerificationContractUnavailableError(
                "Could not read verifyProduct. Check the blockchain RPC and "
                "ensure CONTRACT_ADDRESS points to the updated contract."
            ) from exc
        if int(value[0], 16) == 0:
            return None
        return self._product_record_from_value(value)

    @staticmethod
    def _product_record_from_value(value: Any) -> ProductRecord:
        return ProductRecord(
            manufacturer=Web3.to_checksum_address(value[0]),
            ipfs_digest=bytes(value[1]),
            metadata_hash=bytes(value[2]),
            commit=bytes(value[3]),
            signature=bytes(value[4]),
            batch_no=int(value[5]),
            batch_size=int(value[6]),
            nonce=int(value[7]),
            deadline=int(value[8]),
            registered_at=int(value[9]),
            block_number=int(value[10]),
            state=int(value[11]),
        )

    def is_active_manufacturer_at(self, manufacturer: str, block_number: int) -> bool:
        return bool(
            self.contract.functions.isActiveManufacturerAt(
                Web3.to_checksum_address(manufacturer), block_number
            ).call()
        )

    def is_active_manufacturer(self, manufacturer: str) -> bool:
        address = Web3.to_checksum_address(manufacturer)
        role = self.contract.functions.MANUFACTURER_ROLE().call()
        status = int(self.contract.functions.manufacturerStatus(address).call())
        return status == 1 and bool(self.contract.functions.hasRole(role, address).call())

    def wallet_role(self, account: str) -> str | None:
        address = Web3.to_checksum_address(account)
        if self.contract.functions.hasRole(
            self.contract.functions.CERTIFIER_ROLE().call(), address
        ).call():
            if self.contract.functions.hasRole(
                self.contract.functions.ADMIN_ROLE().call(), address
            ).call():
                return "admin"
            return "certifier"
        if self.is_active_manufacturer(address):
            return "manufacturer"
        return None

    def batch_count(self, manufacturer: str, batch_no: int) -> int:
        return int(
            self.contract.functions.batchCount(
                Web3.to_checksum_address(manufacturer), batch_no
            ).call()
        )

    def same_metadata_other_products(self, metadata_hash: bytes) -> int:
        count = int(self.contract.functions.metadataCount(metadata_hash).call())
        return max(0, count - 1)

    def ensure_manufacturer_role(self, manufacturer: str) -> None:
        if not self.is_active_manufacturer(manufacturer):
            raise ManufacturerRoleRequiredError(
                MANUFACTURER_ROLE_REQUIRED_MESSAGE
            )

    def registration_transaction(
        self, *, product_id: int, ipfs_digest: bytes, metadata_hash: bytes,
        commit: bytes, manufacturer: str, batch_no: int, batch_size: int,
        nonce: int, deadline: int, signature: bytes, check_role: bool = True,
    ) -> dict[str, Any]:
        if check_role:
            self.ensure_manufacturer_role(manufacturer)
        function = self.contract.get_function_by_signature(REGISTRATION_SIGNATURE)
        call = function(
            product_id, ipfs_digest, metadata_hash, commit,
            Web3.to_checksum_address(manufacturer), batch_no, batch_size,
            nonce, deadline, signature,
        )
        return {
            "from": Web3.to_checksum_address(manufacturer),
            "to": self.contract_address,
            "data": call._encode_transaction_data(),
            "chainId": self.chain_id,
        }

    def confirm_registration_transaction(
        self, *, transaction_hash: str, **registration: Any,
    ) -> dict[str, Any]:
        expected = self.registration_transaction(**registration, check_role=False)
        try:
            transaction = self.web3.eth.get_transaction(transaction_hash)
            receipt = self.web3.eth.get_transaction_receipt(transaction_hash)
        except TransactionNotFound as exc:
            raise ValueError("Registration transaction is not yet confirmed") from exc
        if (
            transaction["from"].lower() != expected["from"].lower()
            or not transaction["to"]
            or transaction["to"].lower() != expected["to"].lower()
            or HexBytes(transaction["input"]) != HexBytes(expected["data"])
            or int(receipt["status"]) != 1
        ):
            raise ValueError("Registration transaction does not match the manufacturer and prepared registration")
        events = self.contract.events.ProductRegistrationV2().process_receipt(receipt)
        matching = [
            event["args"] for event in events
            if int(event["args"]["productId"]) == registration["product_id"]
            and event["args"]["manufacturer"].lower() == expected["from"].lower()
        ]
        if len(matching) != 1:
            raise ValueError("Mined transaction did not emit the expected registration event")
        return {
            "transactionHash": HexBytes(transaction_hash).to_0x_hex(),
            "blockNumber": int(receipt["blockNumber"]),
            "productId": registration["product_id"],
        }

    def submit_registration(
        self,
        *,
        product_id: int,
        ipfs_digest: bytes,
        metadata_hash: bytes,
        commit: bytes,
        manufacturer: str,
        batch_no: int,
        batch_size: int,
        nonce: int,
        deadline: int,
        signature: bytes,
        relayer_private_key: str | None,
    ) -> dict[str, Any]:
        if relayer_private_key:
            relayer_address = Account.from_key(relayer_private_key).address
        elif local_development_relayer_enabled():
            accounts = self.web3.eth.accounts
            if not accounts:
                raise RuntimeError(
                    "No unlocked account is available from the local development RPC"
                )
            relayer_address = Web3.to_checksum_address(accounts[0])
        else:
            raise RuntimeError(
                "RELAYER_PRIVATE_KEY must be configured outside local development"
            )

        self.ensure_manufacturer_role(manufacturer)

        function = self.contract.get_function_by_signature(REGISTRATION_SIGNATURE)
        call = function(
            product_id,
            ipfs_digest,
            metadata_hash,
            commit,
            Web3.to_checksum_address(manufacturer),
            batch_no,
            batch_size,
            nonce,
            deadline,
            signature,
        )
        transaction = call.build_transaction(
            {
                "chainId": self.chain_id,
                "from": relayer_address,
                "nonce": self.web3.eth.get_transaction_count(relayer_address),
            }
        )
        transaction["gas"] = call.estimate_gas({"from": relayer_address})
        if "gasPrice" not in transaction and "maxFeePerGas" not in transaction:
            transaction["gasPrice"] = self.web3.eth.gas_price

        if relayer_private_key:
            signed = self.web3.eth.account.sign_transaction(
                transaction, relayer_private_key
            )
            raw_transaction = getattr(signed, "raw_transaction", None)
            if raw_transaction is None:
                raw_transaction = signed.rawTransaction
            transaction_hash = self.web3.eth.send_raw_transaction(raw_transaction)
        else:
            transaction_hash = self.web3.eth.send_transaction(transaction)
        receipt = self.web3.eth.wait_for_transaction_receipt(
            transaction_hash, timeout=120
        )
        if int(receipt["status"]) != 1:
            raise ValueError("Product registration transaction reverted")

        events = self.contract.events.ProductRegistrationV2().process_receipt(receipt)
        matching = [
            event["args"]
            for event in events
            if int(event["args"]["productId"]) == product_id
            and event["args"]["manufacturer"].lower() == manufacturer.lower()
        ]
        if len(matching) != 1:
            raise ValueError(
                "Mined transaction did not emit the expected registration event"
            )
        return {
            "transactionHash": HexBytes(transaction_hash).to_0x_hex(),
            "blockNumber": int(receipt["blockNumber"]),
            "productId": product_id,
        }
