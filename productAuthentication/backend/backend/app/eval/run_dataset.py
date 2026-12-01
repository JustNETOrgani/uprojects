from __future__ import annotations

import argparse
import asyncio
import json
import platform
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

from app.chain_client import ProductRecord
from app.eval.dataset import CHAIN_ID, CONTRACT_ADDRESS, Sample, generate_paper, object_bytes, write_jsonl
from app.eval.fakes import FakeChain, FakeIPFS
from app.eval.metrics import calculate_metrics, write_metric_tables
from app.eval.registration_cases import IsolatedHardhat, run_registration_cases
from app.ipfs_client import digest32_to_cid
from app.verification.pipeline import VerificationConfig, VerifyDependencies, verify
from app.verification.types import Reason

HARD_GATE_REASONS = {
    Reason.QR_INVALID, Reason.NOT_ON_CHAIN, Reason.IPFS_MISMATCH,
    Reason.METADATA_MISMATCH, Reason.SIGNER_INVALID, Reason.SECRET_MISMATCH,
}


class HistoryLog:
    def __init__(self, history: tuple[tuple[str, int], ...]) -> None:
        self.history = list(history)

    def append_registration_scan(self, product_id, registration_key, registered_at, verifier, geo, timestamp):
        earlier = list(self.history)
        self.history.append((geo, timestamp))
        return None, earlier


def _record(values: dict) -> ProductRecord:
    values = dict(values)
    for key in ("ipfs_digest", "metadata_hash", "commit", "signature"):
        values[key] = bytes.fromhex(values[key])
    return ProductRecord(**values)


async def evaluate_sample(
    sample: Sample,
    disabled: frozenset[str] = frozenset(),
) -> dict:
    if sample.record is None or sample.public_json is None or sample.qr_id is None or sample.product_id is None:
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
    log = HistoryLog(sample.scan_history)
    outcome = await verify(
        sample.qr_id, "synthetic-verifier", sample.geo, sample.now,
        VerifyDependencies(
            chain=chain,
            ipfs=ipfs,
            scanlog=log,
            cfg=VerificationConfig(disabled=disabled),
        ),
        mode=sample.mode, qr_secret=sample.qr_secret,
    )
    return {
        "sample_id": sample.sample_id, "group": sample.group,
        "attack_class": sample.attack_class, "label": sample.label,
        "result": outcome.result.value, "score": outcome.score,
        "reasons": [reason.value for reason in outcome.reasons],
        "signals": outcome.signals,
        "hard_gate": any(reason in HARD_GATE_REASONS for reason in outcome.reasons),
        "history_before": len(sample.scan_history), "history_after": len(log.history),
        "receipt": outcome.receipt,
    }


async def run(output: Path, seeds: list[int]) -> None:
    output.mkdir(parents=True, exist_ok=True)
    metric_rows, group_rows, registration_rows = [], [], []
    with IsolatedHardhat() as web3:
        for seed in seeds:
            samples = generate_paper(seed)
            path = output / f"dataset_seed_{seed}.jsonl"
            write_jsonl(samples, path)
            with path.open(encoding="utf-8") as source:
                samples = [Sample(**json.loads(line)) for line in source]
            counts = Counter(sample.group for sample in samples)
            expected_counts = {
                "G1": 1000, "G2": 200, "G3": 200, "A10": 300,
                **{group: 100 for group in
                   ("A1", "A2", "A3", "A4", "A5", "A6p", "A7b", "A8a",
                    "A11", "A12", "A13", "A6", "A7a", "A8b", "A9")},
            }
            if counts != expected_counts:
                raise RuntimeError(f"Unexpected dataset composition for seed {seed}: {counts}")
            verification = [await evaluate_sample(s) for s in samples if s.mode != "registration"]
            registration = run_registration_cases(web3, samples, seed)
            if len(verification) != 2800 or len(registration) != 400:
                raise RuntimeError(f"Incomplete evaluation for seed {seed}")
            with (output / f"outcomes_seed_{seed}.jsonl").open("w", encoding="utf-8", newline="\n") as result_file:
                for result in verification + registration:
                    result_file.write(json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n")
            metric_rows.append({"seed": seed, **calculate_metrics(verification)})
            by_group: dict[str, list[dict]] = defaultdict(list)
            for result in verification:
                by_group[result["group"]].append(result)
            for group, items in by_group.items():
                verdicts = Counter(r["result"] for r in items)
                group_rows.append({
                    "seed": seed, "group": group, "n": len(items),
                    "authentic": verdicts["Authentic"], "suspicious": verdicts["Suspicious"],
                    "counterfeit": verdicts["Counterfeit"], "record_valid": verdicts["RecordValid"],
                    "inconclusive": verdicts["Inconclusive"],
                    "reasons": json.dumps(dict(sorted(Counter(
                        reason for result in items for reason in result["reasons"]
                    ).items())), separators=(",", ":")),
                })
            for group in ("A6", "A7a", "A8b", "A9"):
                items = [r for r in registration if r["group"] == group]
                registration_rows.append({
                    "seed": seed, "group": group, "n": len(items),
                    "reverted": sum(r["reverted"] for r in items),
                })
            if any(not r["reverted"] for r in registration):
                raise RuntimeError(f"A registration attack was accepted for seed {seed}")
            if any(r["result"] != "RecordValid" or r["history_after"] != r["history_before"] or r["receipt"] is not None
                   for r in by_group["G3"]):
                raise RuntimeError(f"Retailer case failed for seed {seed}")
            if any(r["result"] != "Inconclusive" or r["score"] is not None or r["history_after"] != r["history_before"]
                   for r in by_group["A13"]):
                raise RuntimeError(f"Outage case failed for seed {seed}")
            print(f"Seed {seed}: {len(verification)} verification cases, {len(registration)} mined reverts", flush=True)
    write_metric_tables(metric_rows, output / "metrics.csv", output / "metrics.tex")
    _write_csv(output / "verification_groups.csv", group_rows)
    _write_csv(output / "registration_groups.csv", registration_rows)
    spread = []
    for name in ("precision", "recall", "f1", "far", "frr", "roc_auc"):
        values = [float(row[name]) for row in metric_rows]
        spread.append({"metric": name, "min": min(values), "median": statistics.median(values), "max": max(values)})
    _write_csv(output / "metric_spread.csv", spread)
    with (output / "metric_spread.tex").open("w", encoding="utf-8", newline="\n") as table:
        table.write("\\begin{tabular}{lrrr}\nMetric & Min & Median & Max \\\\\n\\hline\n")
        for row in spread:
            table.write(f"{row['metric'].replace('_', ' ').upper()} & {row['min']:.4f} & {row['median']:.4f} & {row['max']:.4f} \\\\\n")
        table.write("\\end{tabular}\n")
    (output / "run_info.json").write_text(json.dumps({
        "seeds": seeds, "python": sys.version, "platform": platform.platform(),
        "chain": "isolated Hardhat", "verification_storage": "in-process fakes",
        "classification": "Authentic accepted; all other conclusive verdicts rejected",
    }, indent=2) + "\n", encoding="utf-8")


def _write_csv(path: Path, rows: list[dict]) -> None:
    import csv

    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate and evaluate the paper's synthetic dataset")
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "data")
    parser.add_argument("--seeds", type=int, nargs="+", default=[11, 22, 33, 44, 55])
    args = parser.parse_args()
    if len(set(args.seeds)) != len(args.seeds):
        parser.error("seeds must be unique")
    asyncio.run(run(args.output, args.seeds))


if __name__ == "__main__":
    main()
