from __future__ import annotations

from typing import Any

from eth_account import Account
from fastapi import APIRouter, HTTPException, status

from app.core.config import settings
from app.scanlog import SQLiteScanLog, ZERO_HASH

router = APIRouter()


@router.get("/log/head")
async def get_published_log_head() -> dict[str, Any]:
    if not settings.SCANLOG_HASH_SALT:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Scan-log hashing is not configured",
        )
    if not settings.OPERATOR_SIGNING_PRIVATE_KEY:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Scan-log operator signing is not configured",
        )
    try:
        state = SQLiteScanLog().publication_state()
        operator = Account.from_key(settings.OPERATOR_SIGNING_PRIVATE_KEY).address
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Published scan-log state is unavailable",
        ) from exc

    return {
        "operator": operator,
        "indexCid": state["index_cid"],
        "ipnsName": state["ipns_name"],
        "headId": state["head_id"],
        "headHash": "0x" + bytes(state["head_hash"] or ZERO_HASH).hex(),
        "headSig": state["head_signature"],
        "ts": state["head_ts"],
        "publishedAt": state["last_publish_ts"],
        "receiptDomain": {
            "name": "ProdAuthScanReceipt",
            "version": "1",
            "chainId": state["chain_id"],
            "verifyingContract": state["contract_address"]
            or settings.CONTRACT_ADDRESS,
        },
    }
