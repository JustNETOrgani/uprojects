from __future__ import annotations

import hashlib
import json
import random
from dataclasses import asdict, dataclass
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from eth_account import Account
from eth_utils import keccak

from app.chain_client import ProductRecord
from app.crypto.aead import build_aad, pad
from app.crypto.binding import commitment, encode_id_code, encode_secret_code
from app.crypto.eip712 import sign
from app.crypto.keys import LocalKeyWrapper
from app.ipfs_client import pack_object
from app.registration import canonical_json

NOW = 1_900_000_000
REGISTERED_AT = NOW - 1_000
CHAIN_ID = 31337
CONTRACT_ADDRESS = "0x" + "12" * 20
GEO = "u4pru"
CLONE_LOCATIONS = ("u4pru", "u4prv", "u4prw", "u4prx", "u4pry",
                   "u4prz", "u4ps0", "u4ps1", "u4ps2", "u4ps3")
ATTACK_GROUPS = {
    "A1": ("malformed_code", 1),
    "A2": ("unknown_identifier", 1),
    "A3": ("wrong_secret", 1),
    "A4": ("tampered_ipfs_blob", 1),
    "A5": ("metadata_mismatch", 1),
    "A6p": ("invalid_or_unregistered_signer", 1),
    "A7b": ("under_review", 1),
    "A8a": ("duplicate_batch", 1),
    "A10": ("cloned_qr_multi_location", 3),
    "A11": ("scan_burst", 1),
    "A12": ("spoofed_location", 1),
}


@dataclass(frozen=True)
class Sample:
    sample_id: str
    group: str
    attack_class: str
    label: int | None
    mode: str
    product_id: int | None = None
    qr_id: str | None = None
    qr_secret: str | None = None
    geo: str = GEO
    now: int = NOW
    scan_history: tuple[tuple[str, int], ...] = ()
    record: dict | None = None
    public_json: str | None = None
    storage: str = "ok"
    signer_active: bool = True
    batch_count: int = 1
    registration_case: str | None = None
    clone_places: int | None = None
    expected: str | None = None


def object_bytes(public_json: str, product_id: int, manufacturer: str) -> bytes:
    identity = f"{manufacturer.lower()}:{product_id}".encode("ascii")
    key = hashlib.sha256(b"synthetic-evaluation-key:" + identity).digest()
    nonce = hashlib.sha256(b"synthetic-evaluation-nonce:" + identity).digest()[:12]
    ciphertext = AESGCM(key).encrypt(nonce, pad(b"{}"), build_aad(product_id, manufacturer, CHAIN_ID))
    wrapper = LocalKeyWrapper(hashlib.sha256(b"synthetic-evaluation-wrapping-key").digest())
    return pack_object(public_json.encode("utf-8"), nonce + ciphertext, wrapper.wrap(key))


def _record_dict(record: ProductRecord) -> dict:
    return {
        key: value.hex() if isinstance(value, bytes) else value
        for key, value in asdict(record).items()
    }


def _samples(groups: list[tuple[str, str, int]], seed: int) -> list[Sample]:
    rng = random.Random(seed)
    key = keccak(text=f"synthetic-evaluation-manufacturer:{seed}")
    wrong_key = keccak(text=f"synthetic-evaluation-wrong-signer:{seed}")
    manufacturer = Account.from_key(key).address
    domain = {
        "name": "AntiCounterfeit", "version": "1", "chainId": CHAIN_ID,
        "verifyingContract": CONTRACT_ADDRESS,
    }
    samples: list[Sample] = []
    pid = 0
    for group, attack_class, count in groups:
        for index in range(count):
            pid += 1
            secret = rng.randbytes(16)
            public = {
                "productName": f"Synthetic product {pid}",
                "category": "evaluation",
                "batchNumber": f"seed-{seed}-batch-{pid}",
                "manufacturingDate": REGISTERED_AT - 1_000,
            }
            public_json = canonical_json(public).decode("utf-8")
            digest = hashlib.sha256(object_bytes(public_json, pid, manufacturer)).digest()
            metadata = keccak(text=public_json)
            if group == "A5":
                metadata = keccak(text="different synthetic metadata")
            batch_no = int.from_bytes(keccak(text=public["batchNumber"]), "big")
            message = {
                "productId": pid, "ipfsDigest": digest, "metadataHash": metadata,
                "commit": commitment(secret, pid), "manufacturer": manufacturer,
                "batchNo": batch_no, "batchSize": 10, "nonce": pid - 1,
                "deadline": NOW + 100,
            }
            signing_key = wrong_key if group == "A6p" and index % 2 == 0 else key
            signature = bytes(sign(signing_key.hex(), domain, message))
            record = ProductRecord(
                manufacturer, digest, metadata, message["commit"], signature,
                batch_no, 10, pid - 1, NOW + 100, REGISTERED_AT, pid + 1,
                2 if group == "A7b" else 0,
            )
            history: tuple[tuple[str, int], ...] = ()
            qr_id = encode_id_code(pid)
            qr_secret = encode_secret_code(secret)
            storage = "ok"
            active = not (group == "A6p" and index % 2 == 1)
            clone_places = None
            expected = None
            if group == "G2" or group == "A12":
                history = ((GEO, NOW - 1),)
            elif group == "A1":
                variant = index % 4
                if variant == 3:
                    qr_secret = "PS1:" + "z" * 32
                else:
                    qr_id = ("PA0:1", "PA1:", "PA1:1:extra")[variant]
            elif group == "A2":
                qr_id = encode_id_code(pid + 1_000_000)
            elif group == "A3":
                qr_secret = encode_secret_code(bytes([secret[0] ^ 1]) + secret[1:])
            elif group == "A4":
                storage = "garbage"
            elif group == "A10":
                per_size = count // 3
                clone_places = (2, 5, 10)[index // per_size]
                position = (index % per_size) % clone_places
                history = tuple((CLONE_LOCATIONS[i], NOW - position + i) for i in range(position))
            elif group == "A11":
                history = tuple((GEO, NOW - 5 + i) for i in range(5))
            elif group == "A13":
                storage = "down"
            if group == "G3":
                expected = "RecordValid"
            elif group == "A13":
                expected = "Inconclusive"
            label = None if group in ("G3", "A13") else int(group in ("G1", "G2"))
            samples.append(Sample(
                sample_id=f"{seed}:{group}:{index:03d}", group=group,
                attack_class=attack_class, label=label,
                mode="record-only" if group == "G3" else "full",
                product_id=pid,
                qr_id=qr_id, qr_secret=None if group == "G3" else qr_secret,
                geo=CLONE_LOCATIONS[len(history)] if group == "A10" else GEO,
                scan_history=history, record=_record_dict(record), public_json=public_json,
                storage=storage, signer_active=active,
                batch_count=11 if group == "A8a" else 1,
                clone_places=clone_places, expected=expected,
            ))
    return samples


def generate(n_auth: int, n_attack: int, seed: int) -> list[Sample]:
    """Generate full-mode cases in the paper's 5:1 and attack-group proportions."""
    if n_auth < 0 or n_auth % 6 or n_attack < 0 or n_attack % 13:
        raise ValueError("n_auth must be divisible by 6 and n_attack by 13")
    groups = [("G1", "genuine_first", n_auth * 5 // 6),
              ("G2", "genuine_rescan", n_auth // 6)]
    groups.extend((group, name, n_attack // 13 * weight)
                  for group, (name, weight) in ATTACK_GROUPS.items())
    return _samples(groups, seed)


def generate_paper(seed: int) -> list[Sample]:
    samples = generate(1_200, 1_300, seed)
    # Separate seed namespaces keep identifiers and synthetic keys independent.
    samples.extend(_samples([("G3", "genuine_retailer_record_only", 200),
                             ("A13", "storage_unavailable", 100)], seed + 1_000_000))
    cases = {
        "A6": ("unregistered", "wrong_key"),
        "A7a": ("suspended", "revoked"),
        "A8b": ("existing_id", "skipped_id"),
        "A9": ("replay", "expired", "wrong_chain", "wrong_contract"),
    }
    for group, variants in cases.items():
        for index in range(100):
            samples.append(Sample(
                sample_id=f"{seed}:{group}:{index:03d}", group=group,
                attack_class=group, label=None, mode="registration",
                registration_case=variants[index % len(variants)],
                expected="revert",
            ))
    return samples


def write_jsonl(samples: list[Sample], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as output:
        for sample in samples:
            output.write(json.dumps(asdict(sample), sort_keys=True, separators=(",", ":")) + "\n")
