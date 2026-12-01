import csv

import pytest

from app.eval.metrics import calculate_metrics, write_metric_tables
from app.eval.sensitivity import (
    apply_configuration,
    one_at_a_time,
    random_perturbations,
    reliability_rows,
)


@pytest.fixture
def outcomes():
    return [
        {"sample_id": "good", "label": 1, "result": "Authentic", "score": 1.0,
         "signals": {"dup": 0, "pattern": 0, "date": 0, "state": 0}, "hard_gate": False},
        {"sample_id": "penalty", "label": 0, "result": "Counterfeit", "score": 0.3,
         "signals": {"dup": 50, "pattern": 0, "date": 20, "state": 0}, "hard_gate": False},
        {"sample_id": "gate", "label": 0, "result": "Counterfeit", "score": 0.0,
         "signals": {}, "hard_gate": True},
        {"sample_id": "inconclusive", "label": None, "result": "Inconclusive", "score": None,
         "signals": {}, "hard_gate": False},
    ]


def test_sensitivity_rescores_soft_signals_but_preserves_hard_gate(outcomes):
    scaled = apply_configuration(outcomes, scales={"dup": 0.75}, tau_lo=40, tau_hi=80)
    assert scaled[0]["result"] == "Authentic"
    assert scaled[1]["score"] == 0.42
    assert scaled[1]["result"] == "Suspicious"
    assert scaled[2]["result"] == "Counterfeit"
    assert scaled[2]["score"] == 0.0
    assert scaled[3]["result"] == "Inconclusive"
    assert len(one_at_a_time(outcomes)) == 13


def test_random_perturbations_are_seeded_and_reliability_uses_fixed_bands(outcomes):
    assert random_perturbations(outcomes, 7, 3) == random_perturbations(outcomes, 7, 3)
    rows = reliability_rows({7: outcomes})
    assert rows[-3:] == [
        {"seed": "all", "band": "[0,40)", "n": 2, "genuine_n": 0, "genuine_share": 0.0},
        {"seed": "all", "band": "[40,80)", "n": 0, "genuine_n": 0, "genuine_share": ""},
        {"seed": "all", "band": "[80,100]", "n": 1, "genuine_n": 1, "genuine_share": 1.0},
    ]


def test_invalid_threshold_order_is_rejected(outcomes):
    with pytest.raises(ValueError, match="tau_lo"):
        apply_configuration(outcomes, tau_lo=81, tau_hi=80)


def test_auc_uses_tie_averaging():
    rows = [
        {"label": 1, "result": "Authentic", "score": 1.0},
        {"label": 1, "result": "Suspicious", "score": 0.8},
        {"label": 0, "result": "Suspicious", "score": 0.8},
        {"label": 0, "result": "Counterfeit", "score": 0.0},
    ]
    assert calculate_metrics(rows)["roc_auc"] == 0.875


def test_metrics_exclude_inconclusive_and_write_tables(tmp_path):
    rows = [
        {"label": 1, "result": "Authentic", "score": 0.9},
        {"label": 1, "result": "Suspicious", "score": 0.7},
        {"label": 0, "result": "Authentic", "score": 0.9},
        {"label": 0, "result": "Counterfeit", "score": 0.1},
        {"label": 1, "result": "Inconclusive", "score": None},
    ]
    measured = calculate_metrics(rows)
    assert measured["n"] == 4
    assert measured["inconclusive"] == 1
    assert (measured["tp"], measured["fp"], measured["fn"], measured["tn"]) == (1, 1, 1, 1)
    assert (measured["precision"], measured["recall"], measured["f1"]) == (0.5, 0.5, 0.5)
    assert (measured["far"], measured["frr"], measured["roc_auc"]) == (0.5, 0.5, 0.625)

    csv_path, latex_path = tmp_path / "metrics.csv", tmp_path / "metrics.tex"
    write_metric_tables([{"seed": 1, **measured}], csv_path, latex_path)
    with csv_path.open(encoding="utf-8") as source:
        assert next(csv.DictReader(source))["inconclusive"] == "1"
    assert "\\begin{tabular}" in latex_path.read_text(encoding="utf-8")
