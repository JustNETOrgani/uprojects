from __future__ import annotations

import json
import secrets
import hmac
from dataclasses import dataclass
from typing import Any, Mapping, Protocol

from eth_utils import keccak, to_checksum_address
from eth_keys.exceptions import BadSignature

from app.core.config import CONFIDENTIAL_FIELDS, PUBLIC_FIELDS
from app.crypto.aead import build_aad, encrypt
from app.crypto.binding import commitment, encode_id_code, encode_secret_code, new_secret
from app.crypto.eip712 import recover, typed_data
from app.crypto.keys import KeyWrapper, new_dek
from app.ipfs_client import FetchResult, IPFSClient, cid_to_digest32, pack_object

PREPARATION_TTL_SECONDS = 600
FINALIZATION_GRACE_SECONDS = 24 * 60 * 60


class RegistrationChain(Protocol):
    chain_id: int

    def next_product_id(self) -> int: ...
    def nonce(self, manufacturer: str) -> int: ...
    def eip712_domain(self) -> dict[str, Any]: ...
    def product_record(self, product_id: int) -> Any | None: ...
    def ensure_manufacturer_role(self, manufacturer: str) -> None: ...
    def submit_registration(self, **kwargs: Any) -> dict[str, Any]: ...
    def registration_transaction(self, **kwargs: Any) -> dict[str, Any]: ...
    def confirm_registration_transaction(self, **kwargs: Any) -> dict[str, Any]: ...


class RegistrationIPFS(Protocol):
    async def put(self, data: bytes) -> str: ...
    async def fetch_verified(self, digest: bytes) -> FetchResult: ...


@dataclass
class PreparedRegistration:
    product_id: int
    manufacturer: str
    public_bytes: bytes
    metadata_hash: bytes
    ipfs_digest: bytes
    cid: str
    commit: bytes
    batch_no: int
    batch_size: int
    nonce: int
    deadline: int
    secret: bytes
    domain: dict[str, Any]

    def message(self) -> dict[str, Any]:
        return {
            "productId": self.product_id,
            "ipfsDigest": self.ipfs_digest,
            "metadataHash": self.metadata_hash,
            "commit": self.commit,
            "manufacturer": self.manufacturer,
            "batchNo": self.batch_no,
            "batchSize": self.batch_size,
            "nonce": self.nonce,
            "deadline": self.deadline,
        }

    def typed_data(self) -> dict[str, Any]:
        uint_fields = {
            "productId",
            "batchNo",
            "batchSize",
            "nonce",
            "deadline",
        }
        message = {
            key: (
                "0x" + value.hex()
                if isinstance(value, bytes)
                else str(value)
                if key in uint_fields
                else value
            )
            for key, value in self.message().items()
        }
        return {
            "types": typed_data(self.domain, message)["types"],
            "primaryType": "ProductRegistration",
            "domain": self.domain,
            "message": message,
        }


def canonical_json(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def validate_fields(
    public_fields: Mapping[str, Any],
    confidential_fields: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    allowed_public = set(PUBLIC_FIELDS)
    allowed_confidential = set(CONFIDENTIAL_FIELDS)
    unexpected_public = set(public_fields) - allowed_public
    unexpected_confidential = set(confidential_fields) - allowed_confidential
    if unexpected_public or unexpected_confidential:
        unexpected = sorted(unexpected_public | unexpected_confidential)
        raise ValueError("Unsupported product fields: " + ", ".join(unexpected))
    missing_public = allowed_public - set(public_fields)
    if missing_public:
        raise ValueError(
            "Missing required public fields: " + ", ".join(sorted(missing_public))
        )
    return dict(public_fields), dict(confidential_fields)


async def prepare_registration(
    public_fields: Mapping[str, Any],
    confidential_fields: Mapping[str, Any],
    batch_size: int,
    manufacturer_addr: str,
    kek: KeyWrapper,
    chain: RegistrationChain,
    ipfs: RegistrationIPFS,
    now: int,
) -> PreparedRegistration:
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    public, confidential = validate_fields(public_fields, confidential_fields)
    manufacturer = to_checksum_address(manufacturer_addr)
    product_id = chain.next_product_id()
    secret = new_secret()
    product_commit = commitment(secret, product_id)
    public_bytes = canonical_json(public)
    metadata_hash = keccak(public_bytes)

    dek = new_dek()
    try:
        encrypted_blob = encrypt(
            dek,
            canonical_json(confidential),
            build_aad(product_id, manufacturer, chain.chain_id),
        )
        wrapped_dek = kek.wrap(dek)
    finally:
        dek = b""

    cid = await ipfs.put(pack_object(public_bytes, encrypted_blob, wrapped_dek))
    digest32 = cid_to_digest32(cid)
    batch_no = int.from_bytes(keccak(public["batchNumber"].encode("utf-8")), "big")
    domain = chain.eip712_domain()
    if int(domain["chainId"]) != chain.chain_id:
        raise ValueError("Contract EIP-712 domain chain ID does not match the RPC")
    if to_checksum_address(domain["verifyingContract"]) != to_checksum_address(
        getattr(chain, "contract_address", domain["verifyingContract"])
    ):
        raise ValueError("Contract EIP-712 domain address does not match the client")

    return PreparedRegistration(
        product_id=product_id,
        manufacturer=manufacturer,
        public_bytes=public_bytes,
        metadata_hash=metadata_hash,
        ipfs_digest=digest32,
        cid=cid,
        commit=product_commit,
        batch_no=batch_no,
        batch_size=batch_size,
        nonce=chain.nonce(manufacturer),
        deadline=now + PREPARATION_TTL_SECONDS,
        secret=secret,
        domain=domain,
    )


class RegistrationService:
    def __init__(
        self,
        chain: RegistrationChain,
        ipfs: RegistrationIPFS,
        kek: KeyWrapper,
        relayer_private_key: str | None,
    ) -> None:
        self.chain = chain
        self.ipfs = ipfs
        self.kek = kek
        self.relayer_private_key = relayer_private_key
        self._prepared: dict[str, PreparedRegistration] = {}
        self._completed: dict[str, tuple[bytes, dict[str, Any], int]] = {}

    async def prepare(
        self,
        public_fields: Mapping[str, Any],
        confidential_fields: Mapping[str, Any],
        batch_size: int,
        manufacturer_addr: str,
        now: int,
    ) -> tuple[str, PreparedRegistration]:
        prepared = await prepare_registration(
            public_fields,
            confidential_fields,
            batch_size,
            manufacturer_addr,
            self.kek,
            self.chain,
            self.ipfs,
            now,
        )
        prep_id = secrets.token_urlsafe(24)
        self._prepared[prep_id] = prepared
        return prep_id, prepared

    def prepared_typed_data(
        self,
        prep_id: str,
        expected_manufacturer: str,
        now: int,
    ) -> dict[str, Any]:
        prepared = self._prepared.get(prep_id)
        if prepared is None or now > prepared.deadline:
            self._prepared.pop(prep_id, None)
            raise ValueError("Registration preparation is missing or expired")
        if prepared.manufacturer.lower() != expected_manufacturer.lower():
            raise ValueError("Registration preparation belongs to another manufacturer")
        return {
            "typedData": prepared.typed_data(),
            "deadline": prepared.deadline,
        }

    def submit(
        self,
        prep_id: str,
        signature: bytes,
        now: int,
        expected_manufacturer: str | None = None,
        defer_finalize: bool = False,
        transaction_hash: str | None = None,
    ) -> dict[str, Any]:
        cached = self._completed.get(prep_id)
        if cached is not None:
            cached_signature, result, expires_at = cached
            if now > expires_at:
                self._completed.pop(prep_id, None)
            else:
                if not hmac.compare_digest(cached_signature, signature):
                    raise ValueError(
                        "Registration preparation was submitted with a different signature"
                    )
                if transaction_hash is not None and (
                    result["transaction"]["transactionHash"].lower() != transaction_hash.lower()
                ):
                    raise ValueError("Registration preparation was submitted with a different transaction")
                if (
                    expected_manufacturer is not None
                    and result["manufacturer"].lower()
                    != expected_manufacturer.lower()
                ):
                    raise ValueError(
                        "Registration preparation belongs to another manufacturer"
                    )
                return dict(result)

        prepared = self._prepared.get(prep_id)
        if prepared is None or (now > prepared.deadline and transaction_hash is None):
            self._prepared.pop(prep_id, None)
            raise ValueError("Registration preparation is missing or expired")
        if (
            expected_manufacturer is not None
            and prepared.manufacturer.lower() != expected_manufacturer.lower()
        ):
            raise ValueError("Registration preparation belongs to another manufacturer")

        try:
            recovered = recover(prepared.domain, prepared.message(), signature)
        except (BadSignature, ValueError) as exc:
            raise ValueError("Invalid registration signature") from exc
        if recovered.lower() != prepared.manufacturer.lower():
            raise ValueError("Registration signature does not match manufacturer")

        registration = dict(
            product_id=prepared.product_id,
            ipfs_digest=prepared.ipfs_digest,
            metadata_hash=prepared.metadata_hash,
            commit=prepared.commit,
            manufacturer=prepared.manufacturer,
            batch_no=prepared.batch_no,
            batch_size=prepared.batch_size,
            nonce=prepared.nonce,
            deadline=prepared.deadline,
            signature=signature,
        )
        if transaction_hash is None:
            transaction = self.chain.submit_registration(
                **registration, relayer_private_key=self.relayer_private_key
            )
        else:
            transaction = self.chain.confirm_registration_transaction(
                **registration, transaction_hash=transaction_hash
            )
        result = {
            "productId": prepared.product_id,
            "cid": prepared.cid,
            "ipfsDigest": "0x" + prepared.ipfs_digest.hex(),
            "transaction": transaction,
            "qrIdCode": encode_id_code(prepared.product_id),
            "qrSecretCode": encode_secret_code(prepared.secret),
            "public": json.loads(prepared.public_bytes),
            "manufacturer": prepared.manufacturer,
        }
        self._completed[prep_id] = (
            signature, result, prepared.deadline + FINALIZATION_GRACE_SECONDS
        )
        if not defer_finalize:
            self.finalize(prep_id)
        return dict(result)

    def wallet_transaction(
        self, prep_id: str, signature: bytes, expected_manufacturer: str, now: int,
    ) -> dict[str, Any]:
        prepared = self._prepared.get(prep_id)
        if prepared is None or now > prepared.deadline:
            raise ValueError("Registration preparation is missing or expired")
        if prepared.manufacturer.lower() != expected_manufacturer.lower():
            raise ValueError("Registration preparation belongs to another manufacturer")
        try:
            signer = recover(prepared.domain, prepared.message(), signature)
        except (BadSignature, ValueError) as exc:
            raise ValueError("Invalid registration signature") from exc
        if signer.lower() != prepared.manufacturer.lower():
            raise ValueError("Registration signature does not match manufacturer")
        return self.chain.registration_transaction(
            product_id=prepared.product_id,
            ipfs_digest=prepared.ipfs_digest,
            metadata_hash=prepared.metadata_hash,
            commit=prepared.commit,
            manufacturer=prepared.manufacturer,
            batch_no=prepared.batch_no,
            batch_size=prepared.batch_size,
            nonce=prepared.nonce,
            deadline=prepared.deadline,
            signature=signature,
        )

    def finalize(self, prep_id: str) -> None:
        prepared = self._prepared.pop(prep_id, None)
        if prepared is not None:
            prepared.secret = b""

    def discard_expired(self, now: int) -> None:
        expired = [
            prep_id
            for prep_id, prepared in self._prepared.items()
            if now > prepared.deadline + FINALIZATION_GRACE_SECONDS
        ]
        for prep_id in expired:
            self.finalize(prep_id)
        for prep_id, (_, _, deadline) in list(self._completed.items()):
            if now > deadline:
                self._completed.pop(prep_id, None)
