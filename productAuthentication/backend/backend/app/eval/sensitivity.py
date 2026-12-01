from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path

from app.eval.metrics import calculate_metrics

PENALTIES = ("dup", "pattern", "date", "state")
METRICS = ("precision", "recall", "f1", "far", "frr", "roc_auc")
BASELINE_THRESHOLDS = {"tau_lo": 40.0, "tau_hi": 80.0}


def _rounded_scaled(value: int, scale: float) -> int:
    return int(value * scale + 0.5)


def apply_configuration(
    results: list[dict],
    *,
    scales: dict[str, float] | None = None,
    tau_lo: float = 40.0,
    tau_hi: float = 80.0,
) -> list[dict]:
    """Re-score stored gate outcomes using their original four soft signals."""
    if tau_lo > tau_hi:
        raise ValueError("tau_lo must not exceed tau_hi")
    scales = scales or {}
    rescored = []
    for row in results:
        updated = dict(row)
        if row.get("label") is None or row.get("result") == "Inconclusive":
            rescored.append(updated)
            continue
        if row.get("hard_gate", False):
            updated["result"], updated["score"] = "Counterfeit", 0.0
        else:
            signals = row.get("signals")
            if not isinstance(signals, dict):
                raise ValueError(f"Missing cached penalty signals for {row.get('sample_id')}")
            points = max(
                0,
                100 - sum(
                    _rounded_scaled(int(signals.get(name, 0)), scales.get(name, 1.0))
                    for name in PENALTIES
                ),
            )
            updated["score"] = points / 100
            if points >= tau_hi:
                updated["result"] = "Authentic"
            elif points >= tau_lo:
                updated["result"] = "Suspicious"
            else:
                updated["result"] = "Counterfeit"
        rescored.append(updated)
    return rescored


def one_at_a_time(results: list[dict]) -> list[dict]:
    configurations: list[tuple[str, str, float, dict, float, float]] = [
        ("baseline", "none", 1.0, {}, 40.0, 80.0)
    ]
    for penalty in PENALTIES:
        for scale in (0.75, 1.25):
            configurations.append(("penalty", penalty, scale, {penalty: scale}, 40.0, 80.0))
    for threshold in ("tau_lo", "tau_hi"):
        for shift in (-5.0, 5.0):
            values = dict(BASELINE_THRESHOLDS)
            values[threshold] += shift
            configurations.append(("threshold", threshold, shift, {}, values["tau_lo"], values["tau_hi"]))
    rows = []
    for kind, parameter, value, scales, tau_lo, tau_hi in configurations:
        scored = apply_configuration(results, scales=scales, tau_lo=tau_lo, tau_hi=tau_hi)
        measured = calculate_metrics(scored)
        rows.append({
            "kind": kind, "parameter": parameter, "value": value,
            "tau_lo": tau_lo, "tau_hi": tau_hi,
            **{metric: measured[metric] for metric in METRICS},
        })
    return rows


def random_perturbations(results: list[dict], seed: int, count: int = 1000) -> list[dict]:
    if count <= 0:
        raise ValueError("count must be positive")
    rng = random.Random(seed)
    rows = []
    for index in range(count):
        scales = {penalty: rng.uniform(0.75, 1.25) for penalty in PENALTIES}
        tau_lo = BASELINE_THRESHOLDS["tau_lo"] + rng.uniform(-5.0, 5.0)
        tau_hi = BASELINE_THRESHOLDS["tau_hi"] + rng.uniform(-5.0, 5.0)
        scored = apply_configuration(results, scales=scales, tau_lo=tau_lo, tau_hi=tau_hi)
        measured = calculate_metrics(scored)
        rows.append({
            "kind": "random", "configuration": index + 1,
            "penalty_scales": json.dumps(scales, sort_keys=True, separators=(",", ":")),
            "tau_lo": tau_lo, "tau_hi": tau_hi,
            **{metric: measured[metric] for metric in METRICS},
        })
    return rows


def reliability_rows(results_by_seed: dict[int, list[dict]]) -> list[dict]:
    bands = ((0, 40, "[0,40)"), (40, 80, "[40,80)"), (80, 101, "[80,100]"))
    rows = []
    combined = []
    for seed, results in results_by_seed.items():
        eligible = [
            row for row in results
            if row.get("label") is not None
            and row.get("result") != "Inconclusive"
            and row.get("score") is not None
        ]
        combined.extend(eligible)
        for lower, upper, name in bands:
            items = [row for row in eligible if lower <= float(row["score"]) * 100 < upper]
            genuine = sum(row["label"] == 1 for row in items)
            rows.append({
                "seed": seed, "band": name, "n": len(items),
                "genuine_n": genuine,
                "genuine_share": genuine / len(items) if items else "",
            })
    for lower, upper, name in bands:
        items = [row for row in combined if lower <= float(row["score"]) * 100 < upper]
        genuine = sum(row["label"] == 1 for row in items)
        rows.append({
            "seed": "all", "band": name, "n": len(items),
            "genuine_n": genuine,
            "genuine_share": genuine / len(items) if items else "",
        })
    return rows


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        raise ValueError(f"Cannot write empty CSV: {path}")
    fieldnames = list(dict.fromkeys(key for row in rows for key in row))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _summary(rows: list[dict], groups: list[str]) -> list[dict]:
    values: dict[tuple, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        key = tuple(row[name] for name in groups)
        for metric in METRICS:
            values[key][metric].append(float(row[metric]))
    summary = []
    for key, metrics_by_name in values.items():
        item = dict(zip(groups, key))
        for metric, scores in metrics_by_name.items():
            item[f"{metric}_min"] = min(scores)
            item[f"{metric}_median"] = statistics.median(scores)
            item[f"{metric}_max"] = max(scores)
        summary.append(item)
    return summary


def _write_sensitivity_tex(path: Path, summary: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as table:
        table.write("\\begin{tabular}{llrrrrrr}\n")
        table.write("Configuration & Setting & Precision & Recall & F1 & FAR & FRR & ROC-AUC \\\\\n\\hline\n")
        for row in summary:
            kind = str(row.get("kind", "")).replace("_", r"\_")
            parameter = str(row.get("parameter", "all")).replace("_", r"\_")
            value = row.get("value", "random")
            setting = f"{parameter}={value}"
            center = [row.get(f"{m}_median", row.get(m, 0.0)) for m in METRICS]
            spread = any(f"{m}_min" in row for m in METRICS)
            formatted = [
                f"{row[f'{m}_min']:.3f}/{row[f'{m}_median']:.3f}/{row[f'{m}_max']:.3f}"
                if spread else f"{center[i]:.3f}"
                for i, m in enumerate(METRICS)
            ]
            table.write(f"{kind} & {setting} & " + " & ".join(formatted) + r" \\" + "\n")
        table.write("\\end{tabular}\n")


def _write_reliability_tex(path: Path, rows: list[dict]) -> None:
    aggregate = [row for row in rows if row["seed"] == "all"]
    with path.open("w", encoding="utf-8", newline="\n") as table:
        table.write("\\begin{tabular}{lrrr}\n")
        table.write("Risk-index band & Samples & Genuine & Genuine share \\\\\n\\hline\n")
        for row in aggregate:
            share = "N/A" if row["genuine_share"] == "" else f"{row['genuine_share']:.3f}"
            table.write(f"{row['band']} & {row['n']} & {row['genuine_n']} & {share} \\\\\n")
        table.write("\\end{tabular}\n")


def run(data_dir: Path, output_dir: Path, seeds: list[int], count: int = 1000) -> None:
    result_by_seed: dict[int, list[dict]] = {}
    sensitivity_rows, random_rows = [], []
    for seed in seeds:
        path = data_dir / f"outcomes_seed_{seed}.jsonl"
        if not path.exists():
            raise FileNotFoundError(f"Run section 12.2 first; missing {path}")
        with path.open(encoding="utf-8") as source:
            results = [
                row for line in source
                if "result" in (row := json.loads(line))
            ]
        if any("signals" not in row or "hard_gate" not in row for row in results if "result" in row):
            raise ValueError(f"{path} lacks cached signals; rerun section 12.2 with the current runner")
        result_by_seed[seed] = results
        for row in one_at_a_time(results):
            sensitivity_rows.append({"seed": seed, **row})
        random_rows.extend({"seed": seed, **row} for row in random_perturbations(results, seed, count))

    summary = _summary(sensitivity_rows, ["kind", "parameter", "value"])
    perturbation_summary = _summary(random_rows, ["kind"])
    for row in perturbation_summary:
        row["parameter"] = "1000 configurations x seeds"
        row["value"] = "random"
    sensitivity_summary = summary + perturbation_summary
    reliability = reliability_rows(result_by_seed)
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(output_dir / "sensitivity.csv", sensitivity_rows + random_rows)
    _write_csv(output_dir / "sensitivity_summary.csv", sensitivity_summary)
    _write_csv(output_dir / "reliability.csv", reliability)
    _write_sensitivity_tex(output_dir / "sensitivity.tex", sensitivity_summary)
    _write_reliability_tex(output_dir / "reliability.tex", reliability)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run fixed-constant sensitivity analysis")
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).parent / "data")
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).parent / "data")
    parser.add_argument("--seeds", type=int, nargs="+", default=[11, 22, 33, 44, 55])
    parser.add_argument("--configurations", type=int, default=1000)
    args = parser.parse_args()
    run(args.data_dir, args.output_dir, args.seeds, args.configurations)


if __name__ == "__main__":
    main()
