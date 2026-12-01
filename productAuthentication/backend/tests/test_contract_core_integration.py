import json
import os
import socket
import subprocess
import time
from pathlib import Path

import pytest
from eth_account import Account
from web3 import Web3

from app.chain_client import ChainClient
from app.crypto.eip712 import sign
from app.crypto.keys import LocalKeyWrapper
from app.eval.fakes import FakeIPFS
from app.registration import RegistrationService
from app.scanlog import SQLiteScanLog
from app.verification.pipeline import VerifyDependencies, verify
from app.verification.types import Reason, Result


@pytest.mark.skipif(
    os.environ.get("RUN_ISOLATED_HARDHAT_TEST") != "1",
    reason="Set RUN_ISOLATED_HARDHAT_TEST=1 to run the isolated Hardhat integration test",
)
@pytest.mark.asyncio
async def test_certifier_manufacturer_registration_and_verification(tmp_path):
    contracts = Path(__file__).resolve().parents[1] / "smart-contracts"
    config = tmp_path / "hardhat.config.js"
    config.write_text("module.exports = { networks: { hardhat: { chainId: 1337 } } };\n")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen(
        ["node", str(contracts / "node_modules" / "hardhat" / "internal" / "cli" / "cli.js"),
         "--config", str(config), "node", "--hostname", "127.0.0.1", "--port", str(port)],
        cwd=contracts,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        web3 = Web3(Web3.HTTPProvider(f"http://127.0.0.1:{port}"))
        for _ in range(100):
            if process.poll() is not None:
                pytest.fail("Isolated Hardhat node exited before becoming ready")
            if web3.is_connected():
                break
            time.sleep(0.1)
        else:
            pytest.fail("Isolated Hardhat node did not become ready")

        artifact = json.loads(
            (contracts / "artifacts" / "contracts" / "AntiCounterfeit.sol" / "AntiCounterfeit.json")
            .read_text(encoding="utf-8")
        )
        admin, certifier = web3.eth.accounts[:2]
        factory = web3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
        receipt = web3.eth.wait_for_transaction_receipt(factory.constructor().transact({"from": admin}))
        contract = web3.eth.contract(address=receipt.contractAddress, abi=artifact["abi"])
        chain = ChainClient(web3, contract, receipt.contractAddress)
        manufacturer = Account.create()

        contract.functions.addCertifier(certifier).transact({"from": admin})
        assert chain.wallet_role(certifier) == "certifier"
        contract.functions.registerManufacturer(manufacturer.address, b"\x01" * 32).transact(
            {"from": certifier}
        )
        assert chain.wallet_role(manufacturer.address) == "manufacturer"
        web3.eth.send_transaction({"from": admin, "to": manufacturer.address, "value": web3.to_wei(1, "ether")})

        ipfs = FakeIPFS()
        service = RegistrationService(chain, ipfs, LocalKeyWrapper(b"\x91" * 32), None)
        now = web3.eth.get_block("latest")["timestamp"]
        prep_id, prepared = await service.prepare(
            {"productName": "Integration product", "category": "test",
             "batchNumber": "B-1", "manufacturingDate": now - 1000},
            {}, 10, manufacturer.address, now,
        )
        signature = sign(manufacturer.key.hex(), prepared.domain, prepared.message())
        tx = service.wallet_transaction(prep_id, signature, manufacturer.address, now)
        tx.update({
            "nonce": web3.eth.get_transaction_count(manufacturer.address),
            "gas": 1_000_000,
            "gasPrice": web3.eth.gas_price,
        })
        signed = manufacturer.sign_transaction(tx)
        tx_hash = web3.eth.send_raw_transaction(signed.raw_transaction)
        mined = web3.eth.wait_for_transaction_receipt(tx_hash)
        assert mined.status == 1
        result = service.submit(
            prep_id, signature, now, expected_manufacturer=manufacturer.address,
            transaction_hash=tx_hash.to_0x_hex(),
        )
        assert web3.eth.get_transaction(tx_hash)["from"] == manufacturer.address

        log = SQLiteScanLog(tmp_path / "scanlog.sqlite3", hash_salt="integration-test")
        deps = VerifyDependencies(chain=chain, ipfs=ipfs, scanlog=log)
        block_before = web3.eth.block_number
        balance_before = web3.eth.get_balance(manufacturer.address)
        first = await verify(result["qrIdCode"], "verifier", "u4pru", now + 120, deps, qr_secret=result["qrSecretCode"])
        second = await verify(result["qrIdCode"], "verifier", "u4pru", now + 121, deps, qr_secret=result["qrSecretCode"])
        assert (first.result, first.score) == (Result.AUTHENTIC, 1.0)
        assert (second.result, second.score) == (Result.SUSPICIOUS, 0.7)
        assert Reason.ALREADY_ACTIVATED in second.reasons
        assert web3.eth.block_number == block_before
        assert web3.eth.get_balance(manufacturer.address) == balance_before
        retail = await verify(result["qrIdCode"], "retailer", "", now + 121, deps, mode="record-only")
        assert (retail.result, retail.receipt) == (Result.RECORD_VALID, None)
        log_head = log.head()
        stored_object = ipfs.objects[prepared.cid]
        ipfs.objects.clear()
        unavailable = await verify(result["qrIdCode"], "verifier", "u4pru", now + 122, deps, qr_secret=result["qrSecretCode"])
        assert (unavailable.result, unavailable.score, unavailable.reasons) == (
            Result.INCONCLUSIVE, None, (Reason.STORAGE_UNAVAILABLE,)
        )
        assert log.head() == log_head
        ipfs.objects[prepared.cid] = stored_object

        contract.functions.suspendManufacturer(manufacturer.address).transact({"from": certifier})
        assert chain.wallet_role(manufacturer.address) is None
        historical = await verify(result["qrIdCode"], "verifier", "u4pru", now + 122, deps, qr_secret=result["qrSecretCode"])
        assert historical.result == Result.SUSPICIOUS
        contract.functions.removeCertifier(certifier).transact({"from": admin})
        assert chain.wallet_role(certifier) is None
    finally:
        process.terminate()
        process.wait(timeout=10)
