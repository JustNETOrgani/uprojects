import json
import shutil

import pytest

from app.eval.report_performance import DATA_DIR, format_report, load_performance


def copy_inputs(tmp_path):
    for name in ("latency.csv", "latency_run_info.json"):
        shutil.copyfile(DATA_DIR / name, tmp_path / name)


def test_report_distinguishes_http_responses_and_complete_pipelines(tmp_path):
    copy_inputs(tmp_path)
    results = load_performance(tmp_path, concurrency=5)
    baseline = results["verification_latency"]
    assert baseline["total_requests"] == 200
    assert baseline["http_2xx"] == 198
    assert baseline["complete_pipeline_requests"] == 3
    assert baseline["average_seconds"] is None
    assert results["qr_processing"]["median_seconds"] == pytest.approx(0.000015)
    report = format_report(results)
    assert "HTTP 2xx: 198/200; complete pipeline: 3/200" in report
    assert "Original mean-latency target: NOT EVALUABLE" in report
    assert "transport errors=2" in report


def test_no_complete_pipeline_p95_is_not_evaluable(tmp_path):
    copy_inputs(tmp_path)
    path = tmp_path / "latency_run_info.json"
    run = json.loads(path.read_text(encoding="utf-8"))
    run["levels"][0]["complete_pipeline_requests"] = 0
    run["levels"][0]["complete_pipeline_p95_ms"] = None
    path.write_text(json.dumps(run), encoding="utf-8")
    report = format_report(load_performance(tmp_path))
    assert "NOT EVALUABLE (no complete pipeline samples)" in report


def test_missing_or_inconsistent_results_raise(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_performance(tmp_path)
    copy_inputs(tmp_path)
    with pytest.raises(ValueError, match="concurrency 2"):
        load_performance(tmp_path, concurrency=2)
    path = tmp_path / "latency_run_info.json"
    run = json.loads(path.read_text(encoding="utf-8"))
    run["levels"][0]["transport_error_counts"] = {"ReadError": 1}
    path.write_text(json.dumps(run), encoding="utf-8")
    with pytest.raises(ValueError, match="do not match requests"):
        load_performance(tmp_path)
