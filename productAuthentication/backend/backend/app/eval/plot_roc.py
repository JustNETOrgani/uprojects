from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from sklearn.metrics import roc_auc_score, roc_curve

from app.eval.metrics import eligible_scored_results

DATA_DIR = Path(__file__).parent / "data"


def plot_roc(input_path: Path, output_path: Path) -> float:
    """Plot the ROC curve for a single saved dataset seed."""
    with input_path.open(encoding="utf-8") as source:
        rows = eligible_scored_results(json.loads(line) for line in source)
    labels = [int(row["label"]) for row in rows]
    scores = [float(row["score"]) for row in rows]
    fpr, tpr, _ = roc_curve(labels, scores, drop_intermediate=False)
    auc = float(roc_auc_score(labels, scores))

    fig, ax = plt.subplots(figsize=(3.5, 3.2), layout="constrained")
    try:
        ax.plot(fpr, tpr, color="#175a9a", linewidth=2, label=f"ROC (AUC = {auc:.4f})")
        ax.plot([0, 1], [0, 1], color="#777777", linestyle="--", linewidth=1,
                label="Chance")
        ax.set(
            xlabel="False positive rate",
            ylabel="True positive rate",
            xlim=(0, 1),
            ylim=(0, 1.02),
            title="Verification ROC curve",
        )
        ax.grid(True, color="#dddddd", linewidth=0.6)
        ax.legend(loc="lower right", fontsize=8)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(output_path, dpi=300)
    finally:
        plt.close(fig)
    return auc


def main() -> None:
    parser = argparse.ArgumentParser(description="Plot ROC from saved evaluation outcomes")
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--output", type=Path, default=DATA_DIR / "roc_curve.pdf",
                        help="Output image path; format is inferred from its extension")
    args = parser.parse_args()
    input_path = args.data_dir / f"outcomes_seed_{args.seed}.jsonl"
    auc = plot_roc(input_path, args.output)
    print(f"Seed {args.seed}: ROC-AUC = {auc:.4f}; saved {args.output}")


if __name__ == "__main__":
    main()
