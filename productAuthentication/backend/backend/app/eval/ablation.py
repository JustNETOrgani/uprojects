from __future__ import annotations

import argparse
import asyncio
import csv
import json
from dataclasses import replace
from pathlib import Path

from app.crypto.binding import (
    decode_id_code,
    decode_secret_code,
    encode_id_code,
    encode_secret_code,
)
from app.eval.dataset import Sample
from app.eval.metrics import calculate_metrics
from app.eval.run_dataset import evaluate_sample

LAYERS = (
    "qr", "ipfs", "chain", "consistency", "signer", "secret",
    "dup", "pattern", "date", "state",
)
METRIC_NAMES = ("precision", "recall", "f1", "far", "frr", "roc_auc")
DETECTED_RESULTS = {"Suspicious", "Counterfeit"}


def _prepare_sample(sample: Sample, layer: str | None) -> Sample:
    if layer == "qr":
        if sample.product_id is None or sample.qr_id is None:
            raise ValueError(f"Missing identifier for {sample.sample_id}")
        qr_id = sample.qr_id
        qr_secret = sample.qr_secret
        if decode_id_code(qr_id) is None:
            qr_id = encode_id_code(sample.product_id)
        if decode_secret_code(qr_secret) is None:
            qr_secret = encode_secret_code(bytes(16))
        return replace(sample, qr_id=qr_id, qr_secret=qr_secret)
    if layer == "chain":
        if sample.product_id is None or sample.qr_id is None:
            raise ValueError(f"Missing identifier for {sample.sample_id}")
        product_id = decode_id_code(sample.qr_id)
        if product_id is not None and product_id != sample.product_id:
            return replace(sample, qr_id=encode_id_code(sample.product_id))
    if layer == "ipfs" and sample.storage != "ok":
        return replace(sample, storage="ok")
    return sample


async def _evaluate_configuration(
    samples: list[Sample],
    layer: str | None,
) -> list[dict]:
    disabled = frozenset({layer}) if layer is not None else frozenset()
    return [
        await evaluate_sample(_prepare_sample(sample, layer), disabled)
        for sample in samples
    ]


def _summary_row(
    configuration: str,
    layer: str | None,
    results: list[dict],
    attack_classes: list[str],
) -> dict:
    row = {
        "configuration": configuration,
        "disabled_layer": layer or "none",
        **calculate_metrics(results),
    }
    for attack_class in attack_classes:
        cases = [
            result for result in results
            if result.get("label") == 0
            and result.get("attack_class") == attack_class
        ]
        if not cases:
            raise ValueError(f"No counterfeit cases for attack class {attack_class}")
        detected = sum(result["result"] in DETECTED_RESULTS for result in cases)
        row[f"{attack_class}_detection_rate"] = detected / len(cases)
    return row


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        raise ValueError(f"Cannot write empty CSV: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _write_latex(path: Path, rows: list[dict], attack_classes: list[str]) -> None:
    def escape(value: str) -> str:
        return value.replace("_", r"\_")

    with path.open("w", encoding="utf-8", newline="\n") as table:
        table.write("\\begin{tabular}{lrrrrrrrrp{9cm}}\n")
        table.write(
            "Configuration & N & Precision & Recall & F1 & FAR & FRR "
            "& ROC-AUC & Inconclusive & Attack-class detection rates \\\\\n\\hline\n"
        )
        for row in rows:
            configuration = escape(row["configuration"])
            rates = ", ".join(
                f"{escape(name)}: "
                f"{row[f'{name}_detection_rate']:.1%}".replace("%", r"\%")
                for name in attack_classes
            )
            values = [
                str(row["n"]),
                *(f"{row[name]:.4f}" for name in METRIC_NAMES),
                str(row["inconclusive"]),
            ]
            table.write(
                f"{configuration} & " + " & ".join(values)
                + f" & {rates} \\\\\n"
            )
        table.write("\\end{tabular}\n")


async def run(
    data_dir: Path,
    output_dir: Path,
    seeds: list[int],
) -> list[dict]:
    if not seeds or len(set(seeds)) != len(seeds):
        raise ValueError("seeds must be a non-empty list of unique values")

    samples_by_seed: dict[int, list[Sample]] = {}
    for seed in seeds:
        path = data_dir / f"dataset_seed_{seed}.jsonl"
        if not path.exists():
            raise FileNotFoundError(f"Run section 12.2 first; missing {path}")
        with path.open(encoding="utf-8") as source:
            samples = [Sample(**json.loads(line)) for line in source]
        verification_samples = [sample for sample in samples if sample.mode != "registration"]
        if not verification_samples:
            raise ValueError(f"No verification samples found in {path}")
        samples_by_seed[seed] = verification_samples

    attack_classes = sorted({
        sample.attack_class
        for samples in samples_by_seed.values()
        for sample in samples
        if sample.label == 0
    })
    configurations = [("baseline", None)] + [
        (f"disable_{layer}", layer) for layer in LAYERS
    ]
    rows = []
    for name, layer in configurations:
        results = []
        for samples in samples_by_seed.values():
            results.extend(await _evaluate_configuration(samples, layer))
        rows.append(_summary_row(name, layer, results, attack_classes))

    output_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(output_dir / "ablation.csv", rows)
    _write_latex(output_dir / "ablation.tex", rows, attack_classes)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Run section 12.5 layer ablation")
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).parent / "data")
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).parent / "data")
    parser.add_argument("--seeds", type=int, nargs="+", default=[11, 22, 33, 44, 55])
    args = parser.parse_args()
    if len(set(args.seeds)) != len(args.seeds):
        parser.error("seeds must be unique")
    asyncio.run(run(args.data_dir, args.output_dir, args.seeds))


if __name__ == "__main__":
    main()
