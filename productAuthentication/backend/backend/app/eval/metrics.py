from __future__ import annotations

import argparse
import csv
import json
import statistics
from pathlib import Path
from typing import Iterable

from sklearn.metrics import f1_score, precision_score, recall_score, roc_auc_score

METRIC_NAMES = ("precision", "recall", "f1", "far", "frr", "roc_auc")
CSV_FIELDS = (
    "seed", "n", "genuine", "counterfeit", "tp", "fp", "fn", "tn",
    *METRIC_NAMES, "inconclusive",
)


def eligible_scored_results(rows: Iterable[dict]) -> list[dict]:
    """Select and validate the conclusive labeled outcomes used for ROC-AUC."""
    eligible = [
        row for row in rows
        if row.get("label") in (0, 1)
        and row.get("result") != "Inconclusive"
    ]
    if not eligible:
        raise ValueError("No labeled conclusive results are available for metrics")
    if any(row.get("score") is None for row in eligible):
        raise ValueError("Every labeled conclusive result must have a pipeline score")
    labels = [int(row["label"]) for row in eligible]
    if set(labels) != {0, 1}:
        raise ValueError("ROC-AUC requires at least one genuine and one counterfeit sample")
    points = [float(row["score"]) * 100 for row in eligible]
    if any(not 0 <= score <= 100 for score in points):
        raise ValueError("Pipeline scores must be in the inclusive range [0, 1]")
    return eligible


def calculate_metrics(results: Iterable[dict]) -> dict[str, int | float]:
    """Calculate section 12.4 metrics from full-mode labeled outcomes."""
    rows = list(results)
    inconclusive = sum(row.get("result") == "Inconclusive" for row in rows)
    eligible = eligible_scored_results(rows)
    labels = [int(row["label"]) for row in eligible]
    accepted = [int(row.get("result") == "Authentic") for row in eligible]
    points = [float(row["score"]) * 100 for row in eligible]

    genuine = sum(label == 1 for label in labels)
    counterfeit = len(labels) - genuine
    tp = sum(label == 1 and prediction == 1 for label, prediction in zip(labels, accepted))
    fp = sum(label == 0 and prediction == 1 for label, prediction in zip(labels, accepted))
    fn = genuine - tp
    tn = counterfeit - fp
    return {
        "n": len(eligible),
        "genuine": genuine,
        "counterfeit": counterfeit,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": float(precision_score(labels, accepted, zero_division=0)),
        "recall": float(recall_score(labels, accepted, zero_division=0)),
        "f1": float(f1_score(labels, accepted, zero_division=0)),
        "far": fp / counterfeit,
        "frr": fn / genuine,
        "roc_auc": float(roc_auc_score(labels, points)),
        "inconclusive": inconclusive,
    }


def write_metric_tables(
    rows: list[dict],
    csv_path: Path,
    latex_path: Path,
) -> None:
    """Write per-seed metrics as CSV and a Min/Median/Max LaTeX tabular."""
    if not rows:
        raise ValueError("At least one metrics row is required")
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    with latex_path.open("w", encoding="utf-8", newline="\n") as table:
        table.write("\\begin{tabular}{lrrr}\n")
        table.write("Metric & Min & Median & Max \\\\\n\\hline\n")
        for name in (*METRIC_NAMES, "inconclusive"):
            values = [float(row[name]) for row in rows]
            if name == "inconclusive":
                formatted = [str(int(value)) for value in (
                    min(values), statistics.median(values), max(values)
                )]
            else:
                formatted = [
                    f"{value:.4f}"
                    for value in (min(values), statistics.median(values), max(values))
                ]
            table.write(
                f"{name.replace('_', ' ').upper()} & "
                + " & ".join(formatted)
                + " \\\\\n"
            )
        table.write("\\end{tabular}\n")


def run(data_dir: Path, seeds: list[int]) -> list[dict]:
    rows = []
    for seed in seeds:
        path = data_dir / f"outcomes_seed_{seed}.jsonl"
        if not path.exists():
            raise FileNotFoundError(f"Run section 12.2 first; missing {path}")
        with path.open(encoding="utf-8") as source:
            outcomes = [json.loads(line) for line in source]
        rows.append({"seed": seed, **calculate_metrics(outcomes)})
    write_metric_tables(rows, data_dir / "metrics.csv", data_dir / "metrics.tex")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Calculate section 12.4 metrics")
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).parent / "data")
    parser.add_argument("--seeds", type=int, nargs="+", default=[11, 22, 33, 44, 55])
    args = parser.parse_args()
    run(args.data_dir, args.seeds)


if __name__ == "__main__":
    main()
