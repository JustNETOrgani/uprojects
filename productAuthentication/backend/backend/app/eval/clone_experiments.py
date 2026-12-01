from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import math
import random
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from typing import Iterable

from eth_utils import keccak

from app.crypto.eip712 import sign
from app.eval.dataset import (
    CHAIN_ID,
    CONTRACT_ADDRESS,
    GEO,
    Sample,
    generate,
    object_bytes,
)
from app.eval.fakes import FakeChain, FakeIPFS
from app.eval.registration_cases import IsolatedHardhat, run_registration_cases
from app.eval.run_dataset import _record
from app.ipfs_client import digest32_to_cid
from app.scanlog import SQLiteScanLog
from app.verification.pipeline import VerifyDependencies, verify
from app.verification.types import Reason, Result, VerifyOutcome

REPEATS = 100
SEED = 126
CLONE_COUNTS = (2, 5, 10)
CLONE_GEOS = (
    "u4prv", "u4prw", "u4prx", "u4pry", "u4prz",
    "u4ps0", "u4ps1", "u4ps2", "u4ps3", "u4ps4",
)
class MemoryScanLog:
    def __init__(self) -> None:
        self.scans: dict[bytes, list[tuple[str, int]]] = {}
        self.entries = 0

    def append_registration_scan(
        self,
        pid: int,
        registration_key: bytes,
        registered_at: int,
        verifier: str,
        geo: str,
        ts: int,
    ) -> tuple[None, list[tuple[str, int]]]:
        previous = self.scans.setdefault(registration_key, [])
        earlier = list(previous)
        previous.append((geo, ts))
        self.entries += 1
        return None, earlier


def _dependencies(sample: Sample, scanlog) -> VerifyDependencies:
    if (
        sample.record is None
        or sample.public_json is None
        or sample.product_id is None
    ):
        raise ValueError(f"Missing verification state for {sample.sample_id}")
    record = _record(sample.record)
    chain = FakeChain(CHAIN_ID, CONTRACT_ADDRESS)
    chain.records[sample.product_id] = record
    chain.active_manufacturers[record.manufacturer.lower()] = sample.signer_active
    chain.batch_counts[(record.manufacturer.lower(), record.batch_no)] = sample.batch_count
    chain.metadata_counts[record.metadata_hash] = 1

    ipfs = FakeIPFS()
    if sample.storage != "down":
        contents = object_bytes(sample.public_json, sample.product_id, record.manufacturer)
        ipfs.objects[digest32_to_cid(record.ipfs_digest)] = (
            contents + b"tampered" if sample.storage == "garbage" else contents
        )
    return VerifyDependencies(chain=chain, ipfs=ipfs, scanlog=scanlog)


async def _verify(sample: Sample, scanlog) -> VerifyOutcome:
    if sample.qr_id is None:
        raise ValueError(f"Missing QR identifier for {sample.sample_id}")
    return await verify(
        sample.qr_id,
        "clone-experiment-verifier",
        sample.geo,
        sample.now,
        _dependencies(sample, scanlog),
        mode=sample.mode,
        qr_secret=sample.qr_secret,
    )


async def _scan_sequence(
    sample: Sample,
    sequence: list[tuple[str, str]],
) -> list[tuple[str, VerifyOutcome]]:
    scanlog = MemoryScanLog()
    outcomes = []
    for index, (kind, geo) in enumerate(sequence):
        scanned = replace(sample, geo=geo, now=sample.now + index)
        outcomes.append((kind, await _verify(scanned, scanlog)))
    return outcomes


def _clone_sequence(k: int, spoofed: bool, rng: random.Random) -> list[tuple[str, str]]:
    clone_geos = [GEO] * k if spoofed else list(CLONE_GEOS[:k])
    sequence = [("genuine", GEO)]
    sequence.extend(("clone", geo) for geo in clone_geos)
    rng.shuffle(sequence)
    return sequence


async def _clone_trial(
    sample: Sample,
    k: int,
    spoofed: bool,
    rng: random.Random,
) -> dict[str, float | int | None]:
    sequence = _clone_sequence(k, spoofed, rng)
    outcomes = await _scan_sequence(sample, sequence)
    clone_results = [
        (index, result)
        for index, ((kind, _), (_, result)) in enumerate(zip(sequence, outcomes))
        if kind == "clone"
    ]
    later_clones = [(index, result) for index, result in clone_results if index > 0]
    detected_later = [
        (index, result)
        for index, result in later_clones
        if result.result in (Result.SUSPICIOUS, Result.COUNTERFEIT)
    ]
    detected_all = sum(
        result.result in (Result.SUSPICIOUS, Result.COUNTERFEIT)
        for _, result in clone_results
    )
    counterfeit_later = sum(
        result.result is Result.COUNTERFEIT for _, result in later_clones
    )
    misclassified = sum(
        (kind == "genuine" and result.result is not Result.AUTHENTIC)
        or (kind == "clone" and result.result is Result.AUTHENTIC)
        for (kind, _), (_, result) in zip(sequence, outcomes)
    )
    return {
        "clone_detection_rate": detected_all / k,
        "clone_detection_rate_after_first": (
            len(detected_later) / len(later_clones) if later_clones else 0.0
        ),
        "clone_first_scan_undetected_rate": float(sequence[0][0] == "clone"),
        "clone_counterfeit_rate_after_first": (
            counterfeit_later / len(later_clones) if later_clones else 0.0
        ),
        "misclassified_fraction_all_scans": misclassified / (k + 1),
        "time_to_first_clone_detection": (
            detected_later[0][0] + 1 if detected_later else None
        ),
    }


async def _legitimate_rescan_trial(sample: Sample, m: int) -> dict[str, float]:
    outcomes = await _scan_sequence(
        sample,
        [("genuine", GEO)] * m,
    )
    results = [outcome for _, outcome in outcomes]
    unexpected = sum(
        outcome.result is Result.COUNTERFEIT
        or (
            outcome.result is Result.SUSPICIOUS
            and Reason.ALREADY_ACTIVATED not in outcome.reasons
        )
        for outcome in results
    )
    activation_warnings = sum(
        outcome.result is Result.SUSPICIOUS
        and Reason.ALREADY_ACTIVATED in outcome.reasons
        for outcome in results[1:]
    )
    return {
        "strict_false_positive_rate": sum(
            outcome.result is not Result.AUTHENTIC for outcome in results
        ) / m,
        "activation_warning_rate": activation_warnings / (m - 1),
        "unexpected_false_positive_rate": unexpected / m,
    }


def _concurrent_outcomes(
    sample: Sample,
    count: int,
    scanlog: SQLiteScanLog,
    pool: ThreadPoolExecutor,
) -> list[VerifyOutcome]:
    barrier = Barrier(count)

    def scan(index: int) -> VerifyOutcome:
        barrier.wait()
        scanned = replace(sample, now=sample.now + index)
        return asyncio.run(_verify(scanned, scanlog))

    futures = [pool.submit(scan, index) for index in range(count)]
    return [future.result() for future in futures]


def _label_swap_sample(sample_a: Sample, sample_b: Sample, seed: int) -> Sample:
    if sample_a.product_id is None or sample_a.record is None:
        raise ValueError("Product A is missing its identifier or record")
    if sample_b.record is None or sample_b.public_json is None:
        raise ValueError("Product B is missing its record or metadata")

    record = dict(sample_b.record)
    manufacturer = record["manufacturer"]
    ipfs_digest = hashlib.sha256(
        object_bytes(sample_b.public_json, sample_a.product_id, manufacturer)
    ).digest()
    record["ipfs_digest"] = ipfs_digest.hex()
    message = {
        "productId": sample_a.product_id,
        "ipfsDigest": ipfs_digest,
        "metadataHash": bytes.fromhex(record["metadata_hash"]),
        "commit": bytes.fromhex(record["commit"]),
        "manufacturer": manufacturer,
        "batchNo": record["batch_no"],
        "batchSize": record["batch_size"],
        "nonce": record["nonce"],
        "deadline": record["deadline"],
    }
    domain = {
        "name": "AntiCounterfeit",
        "version": "1",
        "chainId": CHAIN_ID,
        "verifyingContract": CONTRACT_ADDRESS,
    }
    signing_key = keccak(text=f"synthetic-evaluation-manufacturer:{seed}")
    record["signature"] = bytes(sign(signing_key.hex(), domain, message)).hex()
    return Sample(**{
        **sample_a.__dict__,
        "attack_class": "label_swap",
        "group": "S4",
        "record": record,
        "public_json": sample_b.public_json,
        "storage": "ok",
        "signer_active": True,
        "batch_count": 1,
        "scan_history": (),
    })


def _add_rate(
    rows: list[dict],
    scenario: str,
    parameter: str,
    metric: str,
    successes: int,
    trials: int,
    notes: str = "",
) -> None:
    if trials <= 0 or not 0 <= successes <= trials:
        raise ValueError(f"Invalid rate counts for {scenario}/{metric}")
    rate = successes / trials
    z = 1.96
    denominator = 1 + z * z / trials
    center = (rate + z * z / (2 * trials)) / denominator
    margin = (
        z
        * math.sqrt(rate * (1 - rate) / trials + z * z / (4 * trials * trials))
        / denominator
    )
    rows.append({
        "scenario": scenario,
        "parameter": parameter,
        "metric": metric,
        "n": trials,
        "mean": rate,
        "ci95_low": max(0.0, center - margin),
        "ci95_high": min(1.0, center + margin),
        "ci_method": "Wilson",
        "notes": notes,
    })


def _add_mean(
    rows: list[dict],
    scenario: str,
    parameter: str,
    metric: str,
    values: Iterable[float],
    notes: str = "",
) -> None:
    observations = list(values)
    if not observations:
        rows.append({
            "scenario": scenario, "parameter": parameter, "metric": metric,
            "n": 0, "mean": "", "ci95_low": "", "ci95_high": "",
            "ci_method": "t interval", "notes": notes or "No detections",
        })
        return
    mean = sum(observations) / len(observations)
    if len(observations) < 2:
        margin = 0.0
    else:
        critical = 1.984 if len(observations) >= 100 else 2.009
        margin = critical * (math.sqrt(
            sum((value - mean) ** 2 for value in observations)
            / (len(observations) - 1)
        ) / math.sqrt(len(observations)))
    rows.append({
        "scenario": scenario,
        "parameter": parameter,
        "metric": metric,
        "n": len(observations),
        "mean": mean,
        "ci95_low": mean - margin,
        "ci95_high": mean + margin,
        "ci_method": "t interval",
        "notes": notes,
    })


def _print_rows(rows: list[dict]) -> None:
    for row in rows:
        if row["mean"] == "":
            summary = "no observations"
        else:
            summary = (
                f"mean={float(row['mean']):.4f}, "
                f"95% CI=[{float(row['ci95_low']):.4f}, "
                f"{float(row['ci95_high']):.4f}]"
            )
        print(
            f"{row['scenario']} ({row['parameter']}) "
            f"{row['metric']}: {summary} (n={row['n']}, {row['ci_method']})",
            flush=True,
        )


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        raise ValueError(f"Cannot write empty CSV: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _write_latex(path: Path, rows: list[dict]) -> None:
    def escape(value: str) -> str:
        return (
            value.replace("\\", r"\textbackslash{}")
            .replace("_", r"\_")
            .replace("%", r"\%")
            .replace("&", r"\&")
        )

    with path.open("w", encoding="utf-8", newline="\n") as table:
        table.write("\\begin{tabular}{lllrllp{5cm}}\n")
        table.write(
            "Scenario & Parameter & Measure & N & Mean & 95\\% CI & Notes \\\\\n\\hline\n"
        )
        for row in rows:
            mean = "" if row["mean"] == "" else f"{float(row['mean']):.4f}"
            ci = ""
            if row["mean"] != "":
                ci = (
                    f"{float(row['ci95_low']):.4f}--"
                    f"{float(row['ci95_high']):.4f}"
                )
            table.write(
                f"{escape(row['scenario'])} & {escape(row['parameter'])} "
                f"& {escape(row['metric'])} & {row['n']} & {mean} & {ci} "
                f"& {escape(row['notes'])} \\\\\n"
            )
        table.write("\\end{tabular}\n")


async def run(output_dir: Path, seed: int = SEED) -> list[dict]:
    samples = generate(24, 52, seed)
    genuine = [sample for sample in samples if sample.group == "G1"]
    if len(genuine) < 20:
        raise RuntimeError("The fixed-seed generator did not produce 20 genuine products")
    product = genuine[0]
    retail_units = genuine[:20]
    rows: list[dict] = []

    for k in CLONE_COUNTS:
        rng = random.Random(seed + k)
        trials = [
            await _clone_trial(product, k, False, rng)
            for _ in range(REPEATS)
        ]
        parameter = f"k={k}, distinct geohashes"
        _add_rate(
            rows, "clone", parameter, "clone_detection_rate",
            sum(int(round(float(trial["clone_detection_rate"]) * k)) for trial in trials),
            REPEATS * k,
            "All clone scans; first scan is undetectable by design.",
        )
        denominator = sum(k - int(float(trial["clone_first_scan_undetected_rate"])) for trial in trials)
        numerator = sum(
            round(float(trial["clone_detection_rate_after_first"]) * (
                k - int(float(trial["clone_first_scan_undetected_rate"]))
            ))
            for trial in trials
        )
        _add_rate(
            rows, "clone", parameter, "clone_detection_rate_after_first",
            numerator, denominator,
            "Detection among clone scans after the first full scan.",
        )
        _add_rate(
            rows, "clone", parameter, "clone_first_scan_undetected_rate",
            sum(int(float(trial["clone_first_scan_undetected_rate"])) for trial in trials),
            REPEATS,
            "Share of runs whose first full scan was a counterfeit clone.",
        )
        _add_rate(
            rows, "clone", parameter, "clone_counterfeit_rate_after_first",
            sum(round(float(trial["clone_counterfeit_rate_after_first"]) * (
                k - int(float(trial["clone_first_scan_undetected_rate"]))
            )) for trial in trials),
            denominator,
            "A Counterfeit verdict; Suspicious is not counted here.",
        )
        _add_rate(
            rows, "clone", parameter, "misclassified_fraction_all_scans",
            sum(round(float(trial["misclassified_fraction_all_scans"]) * (k + 1))
                for trial in trials),
            REPEATS * (k + 1),
            "Includes counterfeit clones and the genuine item.",
        )
        _add_mean(
            rows, "clone", parameter, "time_to_first_clone_detection",
            (
                float(trial["time_to_first_clone_detection"])
                for trial in trials
                if trial["time_to_first_clone_detection"] is not None
            ),
            "Scan index, conditional on detecting a clone.",
        )

    for m in (2, 5):
        trials = [
            await _legitimate_rescan_trial(product, m)
            for _ in range(REPEATS)
        ]
        parameter = f"m={m}, same geohash"
        for metric in (
            "strict_false_positive_rate",
            "activation_warning_rate",
            "unexpected_false_positive_rate",
        ):
            successes = sum(round(trial[metric] * (
                m - 1 if metric == "activation_warning_rate" else m
            )) for trial in trials)
            denominator = REPEATS * (
                m - 1 if metric == "activation_warning_rate" else m
            )
            _add_rate(
                rows, "legitimate_rescans", parameter, metric,
                successes, denominator,
                "Strict FPR counts every non-Authentic verdict; unexpected FPR "
                "excludes Suspicious with ALREADY_ACTIVATED.",
            )

    with tempfile.TemporaryDirectory(prefix="clone-concurrency-") as temp_dir:
        for count in (10, 50):
            exact_one = 0
            activation_flagged = 0
            remaining_total = 0
            with ThreadPoolExecutor(max_workers=count) as pool:
                for repetition in range(REPEATS):
                    log = SQLiteScanLog(
                        Path(temp_dir) / f"concurrent-{count}-{repetition}.sqlite3",
                        hash_salt=f"clone-eval-{seed}-{count}-{repetition}",
                    )
                    outcomes = _concurrent_outcomes(product, count, log, pool)
                    authentic = [outcome for outcome in outcomes
                                 if outcome.result is Result.AUTHENTIC]
                    exact_one += int(len(authentic) == 1)
                    others = [outcome for outcome in outcomes
                              if outcome.result is not Result.AUTHENTIC]
                    activation_flagged += sum(
                        outcome.result in (Result.SUSPICIOUS, Result.COUNTERFEIT)
                        and Reason.ALREADY_ACTIVATED in outcome.reasons
                        for outcome in others
                    )
                    remaining_total += len(others)
                    if len(authentic) != 1 or len(others) != count - 1:
                        raise RuntimeError(
                            f"Expected exactly one first scan among {count} concurrent calls"
                        )
                    if any(
                        outcome.result not in (Result.SUSPICIOUS, Result.COUNTERFEIT)
                        or Reason.ALREADY_ACTIVATED not in outcome.reasons
                        for outcome in others
                    ):
                        raise RuntimeError("A later concurrent scan lacked ALREADY_ACTIVATED")
                    if not log.verify_chain():
                        raise RuntimeError("Concurrent scan log hash chain is invalid")
            parameter = f"k={count}, concurrent full-mode scans"
            _add_rate(
                rows, "concurrent_scans", parameter, "exactly_one_authentic_rate",
                exact_one, REPEATS,
            )
            _add_rate(
                rows, "concurrent_scans", parameter,
                "remaining_scans_activation_flagged_rate",
                activation_flagged, remaining_total,
            )

    label_swap = _label_swap_sample(genuine[0], genuine[1], seed)
    expected_rejections = 0
    for _ in range(REPEATS):
        outcome = await _verify(label_swap, MemoryScanLog())
        expected_rejections += int(
            outcome.result is Result.COUNTERFEIT
            and (
                Reason.SECRET_MISMATCH in outcome.reasons
                or Reason.METADATA_MISMATCH in outcome.reasons
            )
        )
    _add_rate(
        rows, "label_swap", "QR A attached to product B record",
        "expected_label_swap_rejection_rate", expected_rejections, REPEATS,
        "Expected SECRET_MISMATCH or METADATA_MISMATCH.",
    )

    for k in CLONE_COUNTS:
        spoof_rng = random.Random(seed + k)
        trials = [
            await _clone_trial(product, k, True, spoof_rng)
            for _ in range(REPEATS)
        ]
        parameter = f"k={k}, all scans report {GEO}"
        _add_rate(
            rows, "spoofed_location", parameter, "clone_detection_rate",
            sum(round(float(trial["clone_detection_rate"]) * k) for trial in trials),
            REPEATS * k,
            "Suspicious or Counterfeit; first clone scans are included.",
        )
        denominator = sum(k - int(float(trial["clone_first_scan_undetected_rate"]))
                          for trial in trials)
        _add_rate(
            rows, "spoofed_location", parameter,
            "clone_detection_rate_after_first",
            sum(round(float(trial["clone_detection_rate_after_first"]) * (
                k - int(float(trial["clone_first_scan_undetected_rate"]))
            )) for trial in trials),
            denominator,
            "Detection among clone scans after the first full scan.",
        )
        _add_rate(
            rows, "spoofed_location", parameter,
            "clone_first_scan_undetected_rate",
            sum(int(float(trial["clone_first_scan_undetected_rate"]))
                for trial in trials),
            REPEATS,
            "Share of runs whose first full scan was a counterfeit clone.",
        )
        _add_rate(
            rows, "spoofed_location", parameter, "clone_counterfeit_rate_after_first",
            sum(round(float(trial["clone_counterfeit_rate_after_first"]) * (
                k - int(float(trial["clone_first_scan_undetected_rate"]))
            )) for trial in trials),
            denominator,
            "Counterfeit only; later Suspicious activation warnings are excluded.",
        )
        _add_rate(
            rows, "spoofed_location", parameter, "misclassified_fraction_all_scans",
            sum(round(float(trial["misclassified_fraction_all_scans"]) * (k + 1))
                for trial in trials),
            REPEATS * (k + 1),
            "Includes counterfeit clones and the genuine item.",
        )
        _add_mean(
            rows, "spoofed_location", parameter,
            "time_to_first_clone_detection",
            (
                float(trial["time_to_first_clone_detection"])
                for trial in trials
                if trial["time_to_first_clone_detection"] is not None
            ),
            "Scan index, conditional on detecting a clone.",
        )

    registration_samples = [
        Sample(
            sample_id=f"{seed}:S6:{case}:{index:03d}",
            group="S6",
            attack_class="registration_replay",
            label=None,
            mode="registration",
            registration_case=case,
        )
        for case in ("replay", "expired", "wrong_chain", "wrong_contract")
        for index in range(REPEATS)
    ]
    with IsolatedHardhat() as web3:
        registration_results = run_registration_cases(web3, registration_samples, seed)
    for case in ("replay", "expired", "wrong_chain", "wrong_contract"):
        attempts = [item for item in registration_results if item["case"] == case]
        reverted = sum(bool(item["reverted"]) for item in attempts)
        if len(attempts) != REPEATS or reverted != REPEATS:
            raise RuntimeError(f"Registration replay scenario failed for {case}")
        _add_rate(
            rows, "registration_replay", case, "reverted_rate", reverted, len(attempts),
            "Every invalid registration transaction must revert on Hardhat.",
        )

    qr_only_trials = []
    for _ in range(REPEATS):
        qr_only_trials.append(await _scan_sequence(
            product,
            [("clone", CLONE_GEOS[0]), ("genuine", GEO)],
        ))
    _add_rate(
        rows, "qr_only_limitation", "clone scanned before genuine",
        "clone_first_acceptance_rate",
        sum(trial[0][1].result is Result.AUTHENTIC for trial in qr_only_trials),
        REPEATS,
        "The first scan cannot distinguish the copied label from the genuine item.",
    )
    _add_rate(
        rows, "qr_only_limitation", "clone scanned before genuine",
        "genuine_later_flagged_rate",
        sum(trial[1][1].result in (Result.SUSPICIOUS, Result.COUNTERFEIT)
            for trial in qr_only_trials),
        REPEATS,
    )
    _add_rate(
        rows, "qr_only_limitation", "clone scanned before genuine",
        "genuine_later_activation_reason_rate",
        sum(Reason.ALREADY_ACTIVATED in trial[1][1].reasons
            for trial in qr_only_trials),
        REPEATS,
    )

    retailer_results = {
        "record_only_valid_rate": 0,
        "record_only_no_log_write_rate": 0,
        "first_full_authentic_rate": 0,
    }
    for _ in range(REPEATS):
        log = MemoryScanLog()
        valid = full_authentic = 0
        no_record_only_writes = True
        for unit in retail_units:
            record_only = replace(unit, mode="record-only", qr_secret=None)
            entries_before = log.entries
            outcome = await _verify(record_only, log)
            valid += int(outcome.result is Result.RECORD_VALID)
            no_record_only_writes = (
                no_record_only_writes and log.entries == entries_before
            )
            full = await _verify(unit, log)
            full_authentic += int(full.result is Result.AUTHENTIC)
        retailer_results["record_only_valid_rate"] += int(valid == len(retail_units))
        retailer_results["record_only_no_log_write_rate"] += int(no_record_only_writes)
        retailer_results["first_full_authentic_rate"] += int(
            full_authentic == len(retail_units)
        )
        if log.entries != len(retail_units):
            raise RuntimeError("Retailer checks unexpectedly changed the scan log")
    for metric, successes in retailer_results.items():
        _add_rate(
            rows, "retailer_record_only", "20 units per repetition",
            metric, successes, REPEATS,
        )

    _print_rows(rows)
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(output_dir / "clone_experiments.csv", rows)
    _write_latex(output_dir / "clone_experiments.tex", rows)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Run section 12.6 clone experiments")
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).parent / "data")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    asyncio.run(run(args.output_dir, args.seed))


if __name__ == "__main__":
    main()
