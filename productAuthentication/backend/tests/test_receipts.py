from eth_account import Account

from app.receipts import ReceiptSigner, verify_receipt
from app.scanlog import ScanEntry


def test_signed_scan_receipt_round_trip_and_tamper_detection():
    operator = Account.create()
    signer = ReceiptSigner(
        operator.key.hex(),
        chain_id=31337,
        contract_address="0x" + "12" * 20,
    )
    entry = ScanEntry(
        id=4,
        pid=17,
        verifier_hash=b"\x01" * 32,
        geo="u4pru",
        ts=1_900_000_000,
        leaf=b"\x02" * 32,
        prev_hash=b"\x03" * 32,
        entry_hash=b"\x04" * 32,
    )
    receipt = signer.issue_receipt(entry, (4, entry.entry_hash), True)

    assert signer.address.lower() == operator.address.lower()
    assert verify_receipt(receipt, signer.address, signer.domain)
    assert not verify_receipt(
        {**receipt, "headId": 5},
        signer.address,
        signer.domain,
    )
    assert not verify_receipt(
        receipt,
        Account.create().address,
        signer.domain,
    )
    assert not verify_receipt(
        {**receipt, "entryHash": "0x12"},
        signer.address,
        signer.domain,
    )
