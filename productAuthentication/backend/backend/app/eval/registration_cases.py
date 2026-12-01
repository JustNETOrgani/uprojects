from __future__ import annotations

import json
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from eth_account import Account
from eth_utils import keccak
from web3 import Web3

from app.crypto.eip712 import sign
from app.eval.dataset import Sample

CONTRACTS = Path(__file__).resolve().parents[3] / "smart-contracts"


class IsolatedHardhat:
    def __enter__(self) -> Web3:
        self.temp = tempfile.TemporaryDirectory(prefix="evaluation-hardhat-")
        config = Path(self.temp.name) / "hardhat.config.js"
        config.write_text(
            "module.exports = {networks: {hardhat: {chainId: 1337, "
            "throwOnTransactionFailures: false}}};\n", encoding="utf-8",
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.process = subprocess.Popen(
            ["node", str(CONTRACTS / "node_modules" / "hardhat" / "internal" / "cli" / "cli.js"),
             "--config", str(config), "node", "--hostname", "127.0.0.1", "--port", str(port)],
            cwd=CONTRACTS, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        self.web3 = Web3(Web3.HTTPProvider(f"http://127.0.0.1:{port}"))
        for _ in range(150):
            if self.process.poll() is not None:
                error = self.process.stderr.read().decode("utf-8", errors="replace")
                self.__exit__(None, None, None)
                raise RuntimeError(f"Isolated Hardhat exited: {error}")
            if self.web3.is_connected():
                return self.web3
            time.sleep(0.1)
        self.__exit__(None, None, None)
        raise TimeoutError("Isolated Hardhat did not start")

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=10)
        if self.process.stderr:
            self.process.stderr.close()
        self.temp.cleanup()


def run_registration_cases(web3: Web3, samples: list[Sample], seed: int) -> list[dict]:
    artifact = json.loads(
        (CONTRACTS / "artifacts" / "contracts" / "AntiCounterfeit.sol" / "AntiCounterfeit.json")
        .read_text(encoding="utf-8")
    )
    admin = web3.eth.accounts[0]
    factory = web3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
    receipt = web3.eth.wait_for_transaction_receipt(factory.constructor().transact({"from": admin}))
    if receipt.status != 1:
        raise RuntimeError("Evaluation contract deployment failed")
    contract = web3.eth.contract(address=receipt.contractAddress, abi=artifact["abi"])
    accounts = {
        name: Account.from_key(keccak(text=f"synthetic-contract-eval:{seed}:{name}"))
        for name in ("active", "unregistered", "suspended", "revoked", "wrong")
    }

    def transact(function) -> None:
        result = web3.eth.wait_for_transaction_receipt(function.transact({"from": admin}))
        if result.status != 1:
            raise RuntimeError("Evaluation contract setup transaction failed")

    for name in ("active", "suspended", "revoked"):
        transact(contract.functions.registerManufacturer(accounts[name].address, b"\x01" * 32))
    transact(contract.functions.suspendManufacturer(accounts["suspended"].address))
    transact(contract.functions.revokeManufacturer(accounts["revoked"].address))
    domain = {
        "name": "AntiCounterfeit", "version": "1", "chainId": web3.eth.chain_id,
        "verifyingContract": contract.address,
    }
    active = accounts["active"]
    deadline = int(web3.eth.get_block("latest")["timestamp"]) + 1_000_000
    fields = {
        "productId": 1, "ipfsDigest": b"\x01" * 32, "metadataHash": b"\x02" * 32,
        "commit": b"\x03" * 32, "manufacturer": active.address, "batchNo": 1,
        "batchSize": 10, "nonce": 0, "deadline": deadline,
    }

    def transaction(message: dict, signature: bytes):
        return contract.functions.registerProduct(
            message["productId"], message["ipfsDigest"], message["metadataHash"],
            message["commit"], message["manufacturer"], message["batchNo"],
            message["batchSize"], message["nonce"], message["deadline"], signature,
        )

    used_signature = bytes(sign(active.key.hex(), domain, fields))
    transact(transaction(fields, used_signature))
    results = []
    for sample in samples:
        if sample.mode != "registration":
            continue
        case = sample.registration_case
        message = {
            **fields,
            "productId": contract.functions.nextProductId().call(),
            "nonce": contract.functions.nonces(active.address).call(),
            "batchNo": int.from_bytes(keccak(text=sample.sample_id), "big"),
        }
        signer = active
        signing_domain = domain
        if case in ("unregistered", "suspended", "revoked"):
            signer = accounts[case]
            message["manufacturer"] = signer.address
            message["nonce"] = 0
        elif case == "wrong_key":
            signer = accounts["wrong"]
        elif case == "existing_id":
            message["productId"] = 1
        elif case == "skipped_id":
            message["productId"] += 1
        elif case == "expired":
            message["deadline"] = 0
        elif case == "wrong_chain":
            signing_domain = {**domain, "chainId": web3.eth.chain_id + 1}
        elif case == "wrong_contract":
            signing_domain = {**domain, "verifyingContract": accounts["wrong"].address}
        elif case == "replay":
            used_signature = bytes(sign(active.key.hex(), domain, message))
            transact(transaction(message, used_signature))
        else:
            raise ValueError(f"Unknown registration case: {case}")
        signature = used_signature if case == "replay" else bytes(sign(signer.key.hex(), signing_domain, message))
        tx_hash = transaction(message, signature).transact({"from": admin, "gas": 1_000_000})
        mined = web3.eth.wait_for_transaction_receipt(tx_hash)
        results.append({
            "sample_id": sample.sample_id, "group": sample.group, "case": case,
            "reverted": int(mined.status) == 0,
            "gas_used": int(mined.gasUsed),
        })
    return results
