import json

import pytest

from app.eval.plot_roc import plot_roc


def test_plot_roc_uses_labeled_conclusive_scores(tmp_path):
    rows = [
        {"label": 1, "result": "Authentic", "score": 0.9},
        {"label": 1, "result": "Suspicious", "score": 0.4},
        {"label": 0, "result": "Counterfeit", "score": 0.2},
        {"label": 0, "result": "Authentic", "score": 0.8},
        {"label": 0, "result": "Inconclusive", "score": None},
        {"label": None, "result": "RecordValid", "score": None},
    ]
    source = tmp_path / "outcomes.jsonl"
    source.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    output = tmp_path / "plots" / "roc.pdf"

    assert plot_roc(source, output) == pytest.approx(0.75)
    assert output.is_file() and output.stat().st_size > 0


def test_plot_roc_rejects_missing_class(tmp_path):
    source = tmp_path / "outcomes.jsonl"
    source.write_text(
        json.dumps({"label": 1, "result": "Authentic", "score": 1.0}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="genuine and one counterfeit"):
        plot_roc(source, tmp_path / "roc.png")
