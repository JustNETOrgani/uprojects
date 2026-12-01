import csv
import json
import shutil

import pytest

from app.eval.report_results import DATA_DIR, format_report, load_results


def test_report_reads_updated_results_and_preserves_failures(tmp_path):
    for name in (
        "metrics.csv", "verification_groups.csv", "registration_groups.csv",
        "sensitivity_summary.csv", "ablation.csv", "clone_experiments.csv",
        "run_info.json", "latency_run_info.json",
    ):
        shutil.copyfile(DATA_DIR / name, tmp_path / name)

    metrics_path = tmp_path / "metrics.csv"
    with metrics_path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        fields = reader.fieldnames
        rows = list(reader)
    rows[0]["fp"] = "123"
    with metrics_path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    latency_path = tmp_path / "latency_run_info.json"
    latency = json.loads(latency_path.read_text(encoding="utf-8"))
    latency["levels"][0]["complete_pipeline_p95_ms"] = None
    latency["levels"][0]["transport_error_counts"] = {"ReadError": 3}
    latency_path.write_text(json.dumps(latency), encoding="utf-8")

    results = load_results(tmp_path)
    report = format_report(results)
    assert results["classification"]["per_seed"][0]["fp"] == 123
    assert "Seed 11: TP=1000, FP=123" in report
    assert "full p95=n/a" in report
    assert "transport errors=3" in report
    assert "registration" in report


def test_missing_results_fail_explicitly(tmp_path):
    with pytest.raises(FileNotFoundError, match="metrics.csv"):
        load_results(tmp_path)
