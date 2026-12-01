from __future__ import annotations

from typing import Any, Mapping

from eth_account import Account
from eth_account.messages import encode_defunct, encode_typed_data
from eth_utils import to_checksum_address

SCAN_RECEIPT_TYPES = {
    "ScanReceipt": [
        {"name": "pid", "type": "uint256"},
        {"name": "entryId", "type": "uint256"},
        {"name": "entryHash", "type": "bytes32"},
        {"name": "headId", "type": "uint256"},
        {"name": "headHash", "type": "bytes32"},
        {"name": "isFirst", "type": "bool"},
        {"name": "ts", "type": "uint256"},
    ]
}


def _typed_message(domain: Mapping[str, Any], receipt: Mapping[str, Any]) -> dict[str, Any]:
    message = {
        key: receipt[key]
        for key in ("pid", "entryId", "entryHash", "headId", "headHash", "isFirst", "ts")
    }
    return {
        "types": SCAN_RECEIPT_TYPES,
        "primaryType": "ScanReceipt",
        "domain": dict(domain),
        "message": message,
    }


class ReceiptSigner:
    def __init__(
        self,
        private_key: str,
        chain_id: int,
        contract_address: str,
    ) -> None:
        self._account = Account.from_key(private_key)
        self.domain = {
            "name": "ProdAuthScanReceipt",
            "version": "1",
            "chainId": chain_id,
            "verifyingContract": to_checksum_address(contract_address),
        }

    @property
    def address(self) -> str:
        return self._account.address

    def issue_receipt(self, entry: Any, head: tuple[int, bytes], is_first: bool) -> dict[str, Any]:
        head_id, head_hash = head
        receipt = {
            "pid": int(entry.pid),
            "entryId": int(entry.id),
            "entryHash": "0x" + bytes(entry.entry_hash).hex(),
            "headId": int(head_id),
            "headHash": "0x" + bytes(head_hash).hex(),
            "isFirst": bool(is_first),
            "ts": int(entry.ts),
        }
        signable = encode_typed_data(
            full_message=_typed_message(self.domain, receipt)
        )
        receipt["signature"] = self._account.sign_message(signable).signature.hex()
        return receipt

    def sign_log_head(self, head_id: int, head_hash: bytes, ts: int) -> str:
        if len(head_hash) != 32:
            raise ValueError("scan-log head hash must be 32 bytes")
        message = encode_defunct(
            text=f"ProdAuthScanLogHead:{head_id}:0x{head_hash.hex()}:{ts}"
        )
        return self._account.sign_message(message).signature.hex()


def verify_receipt(
    receipt: Mapping[str, Any],
    operator_address: str,
    domain: Mapping[str, Any],
) -> bool:
    try:
        if len(bytes.fromhex(str(receipt["entryHash"]).removeprefix("0x"))) != 32:
            return False
        if len(bytes.fromhex(str(receipt["headHash"]).removeprefix("0x"))) != 32:
            return False
        signature = bytes.fromhex(str(receipt["signature"]).removeprefix("0x"))
        signable = encode_typed_data(
            full_message=_typed_message(domain, receipt)
        )
        recovered = Account.recover_message(signable, signature=signature)
        return to_checksum_address(recovered) == to_checksum_address(operator_address)
    except (KeyError, TypeError, ValueError):
        return False


def verify_log_head(
    head: Mapping[str, Any],
    operator_address: str,
) -> bool:
    try:
        head_id = int(head["headId"])
        head_hash = bytes.fromhex(str(head["headHash"]).removeprefix("0x"))
        ts = int(head["ts"])
        signature = bytes.fromhex(str(head["signature"]).removeprefix("0x"))
        if head_id < 0 or len(head_hash) != 32:
            return False
        message = encode_defunct(
            text=f"ProdAuthScanLogHead:{head_id}:0x{head_hash.hex()}:{ts}"
        )
        recovered = Account.recover_message(message, signature=signature)
        return to_checksum_address(recovered) == to_checksum_address(operator_address)
    except (KeyError, TypeError, ValueError):
        return False
