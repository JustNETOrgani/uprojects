from __future__ import annotations

import argparse
import csv
import json
import statistics
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
METRICS = ("precision", "recall", "f1", "far", "frr", "roc_auc")
CLONE_METRICS = {
    "clone_detection_rate",
    "clone_detection_rate_after_first",
    "clone_counterfeit_rate_after_first",
    "strict_false_positive_rate",
    "unexpected_false_positive_rate",
    "exactly_one_authentic_rate",
    "expected_label_swap_rejection_rate",
    "reverted_rate",
    "clone_first_acceptance_rate",
    "genuine_later_flagged_rate",
    "record_only_valid_rate",
    "record_only_no_log_write_rate",
    "first_full_authentic_rate",
}


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source))
    if not rows:
        raise ValueError(f"No results in {path}")
    return rows


def load_results(data_dir: Path) -> dict:
    metrics = read_csv(data_dir / "metrics.csv")
    verification = read_csv(data_dir / "verification_groups.csv")
    registration = read_csv(data_dir / "registration_groups.csv")
    sensitivity = read_csv(data_dir / "sensitivity_summary.csv")
    ablation = read_csv(data_dir / "ablation.csv")
    clones = read_csv(data_dir / "clone_experiments.csv")
    with (data_dir / "run_info.json").open(encoding="utf-8") as source:
        dataset_info = json.load(source)
    with (data_dir / "latency_run_info.json").open(encoding="utf-8") as source:
        latency = json.load(source)

    random_rows = [row for row in sensitivity if row["kind"] == "random"]
    if len(random_rows) != 1:
        raise ValueError("Expected exactly one random sensitivity summary row")
    random = random_rows[0]
    return {
        "dataset": {
            "seeds": dataset_info["seeds"],
            "verification_cases": sum(int(row["n"]) for row in verification),
            "registration_cases": sum(int(row["n"]) for row in registration),
            "registration_reverted": sum(int(row["reverted"]) for row in registration),
            "retailer_record_valid": sum(
                int(row["record_valid"]) for row in verification if row["group"] == "G3"
            ),
            "storage_inconclusive": sum(
                int(row["inconclusive"]) for row in verification if row["group"] == "A13"
            ),
        },
        "sensitivity": {
            metric: {
                stat: float(random[f"{metric}_{stat}"])
                for stat in ("min", "median", "max")
            }
            for metric in METRICS
        },
        "classification": {
            "per_seed": [
                {
                    **{name: int(row[name]) for name in (
                        "seed", "n", "tp", "fp", "fn", "tn", "inconclusive"
                    )},
                    **{name: float(row[name]) for name in METRICS},
                }
                for row in metrics
            ],
        },
        "ablation": [
            {
                "configuration": row["configuration"],
                **{name: float(row[name]) for name in METRICS},
            }
            for row in ablation
        ],
        "clone_experiments": [
            {
                "scenario": row["scenario"],
                "parameter": row["parameter"],
                "metric": row["metric"],
                "n": int(row["n"]),
                "mean": float(row["mean"]),
                "ci95_low": float(row["ci95_low"]),
                "ci95_high": float(row["ci95_high"]),
            }
            for row in clones if row["metric"] in CLONE_METRICS
        ],
        "latency": latency,
    }


def format_report(results: dict) -> str:
    lines = ["EVALUATION RESULTS REPORT", "=" * 70]
    dataset = results["dataset"]
    lines.extend([
        "",
        "12.2 Synthetic Dataset:",
        f"  Seeds: {', '.join(str(seed) for seed in dataset['seeds'])}",
        f"  Cases: {dataset['verification_cases']:,} verification and "
        f"{dataset['registration_cases']:,} registration",
        f"  Registration attacks reverted: {dataset['registration_reverted']:,}/"
        f"{dataset['registration_cases']:,}",
        f"  Retailer RecordValid: {dataset['retailer_record_valid']:,}; "
        f"storage Inconclusive: {dataset['storage_inconclusive']:,}",
        "",
        "12.3 Sensitivity (random configurations, min / median / max):",
    ])
    for metric, values in results["sensitivity"].items():
        lines.append(
            f"  {metric.upper():9s}: {values['min']:.4f} / "
            f"{values['median']:.4f} / {values['max']:.4f}"
        )

    rows = results["classification"]["per_seed"]
    lines.extend(["", "12.4 Classification (per seed):"])
    for row in rows:
        lines.append(
            f"  Seed {row['seed']}: TP={row['tp']}, FP={row['fp']}, "
            f"FN={row['fn']}, TN={row['tn']}; Inconclusive={row['inconclusive']}"
        )
    for name in METRICS:
        values = [row[name] for row in rows]
        lines.append(
            f"  {name.upper():9s}: min={min(values):.4f}, "
            f"median={statistics.median(values):.4f}, max={max(values):.4f}"
        )
    lines.extend(["", "12.5 Layer Ablation:", "  Configuration              Precision   FAR      ROC-AUC"])
    for row in results["ablation"]:
        lines.append(
            f"  {row['configuration']:25s}  {row['precision']:.4f}    "
            f"{row['far']:.4f}   {row['roc_auc']:.4f}"
        )
    lines.extend(["", "12.6 Clone and Binding Experiments:"])
    for row in results["clone_experiments"]:
        lines.append(
            f"  {row['scenario']} ({row['parameter']}): {row['metric']} = "
            f"{row['mean']:.1%} (n={row['n']}, "
            f"95% CI {row['ci95_low']:.1%}--{row['ci95_high']:.1%})"
        )
    latency = results["latency"]
    lines.extend([
        "",
        "12.7 Verification Latency and Throughput:",
        f"  Full-pipeline p95 target: {latency['latency_target_p95_ms'] / 1000:.2f}s",
    ])
    for level in latency["levels"]:
        p95 = level["complete_pipeline_p95_ms"]
        p95_text = "n/a" if p95 is None else f"{p95 / 1000:.2f}s"
        errors = sum(level["transport_error_counts"].values())
        unavailable = level["reason_counts"].get("STORAGE_UNAVAILABLE", 0)
        lines.append(
            f"  Concurrency {level['concurrency']:2d}: "
            f"HTTP p50/p95/p99={level['http_p50_ms'] / 1000:.2f}/"
            f"{level['http_p95_ms'] / 1000:.2f}/{level['http_p99_ms'] / 1000:.2f}s; "
            f"full p95={p95_text}, completed={level['complete_pipeline_requests']}/"
            f"{level['requests']}, full={level['complete_pipeline_throughput_rps']:.3f}/s, "
            f"storage unavailable={unavailable}, transport errors={errors}"
        )
    reference = latency["ethereum_mainnet_reference"]
    lines.extend([
        "",
        "Ethereum Gas-Based Registration Ceilings (not observed mainnet throughput):",
        f"  Assumptions: {reference['block_gas_limit']:,} gas/block; "
        f"{reference['block_time_seconds']}s/block",
        f"  Manufacturer: {reference['manufacturer_registration_gas_per_tx']:,} gas, "
        f"{reference['manufacturer_registration_rtc_transactions_per_second']:.2f} tx/s",
        f"  Product: {reference['product_registration_gas_per_tx']:,} gas, "
        f"{reference['product_registration_rtc_transactions_per_second']:.2f} tx/s",
        "",
        "Notes: Synthetic results are not real-world accuracy estimates. "
        "Latency percentiles include transport failures; full-pipeline p95 uses "
        "only completed requests and may have a small sample.",
        "Verification uses eth_call, not a mined transaction.",
    ])
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Report saved evaluation results; does not rerun tests")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--output", type=Path, default=DATA_DIR / "evaluation_report.json")
    args = parser.parse_args()
    if args.output.resolve() in {
        (args.data_dir / name).resolve()
        for name in (
            "metrics.csv", "verification_groups.csv", "registration_groups.csv",
            "sensitivity_summary.csv", "ablation.csv", "clone_experiments.csv",
            "run_info.json", "latency_run_info.json",
        )
    }:
        parser.error("Output must not overwrite an evaluation input")
    results = load_results(args.data_dir)
    report = format_report(results)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(report)
    print(f"\nResults saved to: {args.output}")


if __name__ == "__main__":
    main()
