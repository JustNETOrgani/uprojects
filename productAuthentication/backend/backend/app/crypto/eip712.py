from typing import Any

from eth_account import Account
from eth_account.messages import encode_typed_data

TYPES = {
    "EIP712Domain": [
        {"name": "name", "type": "string"},
        {"name": "version", "type": "string"},
        {"name": "chainId", "type": "uint256"},
        {"name": "verifyingContract", "type": "address"},
    ],
    "ProductRegistration": [
        {"name": "productId", "type": "uint256"},
        {"name": "ipfsDigest", "type": "bytes32"},
        {"name": "metadataHash", "type": "bytes32"},
        {"name": "commit", "type": "bytes32"},
        {"name": "manufacturer", "type": "address"},
        {"name": "batchNo", "type": "uint256"},
        {"name": "batchSize", "type": "uint256"},
        {"name": "nonce", "type": "uint256"},
        {"name": "deadline", "type": "uint256"},
    ],
}


def typed_data(domain: dict[str, Any], message: dict[str, Any]) -> dict[str, Any]:
    return {
        "types": TYPES,
        "primaryType": "ProductRegistration",
        "domain": domain,
        "message": message,
    }


def sign(private_key: str, domain: dict[str, Any], message: dict[str, Any]) -> bytes:
    """Test/evaluation helper; production signatures come from the dApp wallet."""
    signable = encode_typed_data(full_message=typed_data(domain, message))
    return Account.sign_message(signable, private_key).signature


def recover(
    domain: dict[str, Any],
    message: dict[str, Any],
    signature: bytes | str,
) -> str:
    signable = encode_typed_data(full_message=typed_data(domain, message))
    return Account.recover_message(signable, signature=signature)
