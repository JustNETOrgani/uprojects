import httpx
import pytest

from app.eval.bench_latency import (
    _run_level,
    _write_latex,
    percentile,
    real_throughput_ceiling,
)
from app.verification.timing import STAGES


def test_percentile_interpolates_between_observations():
    assert percentile([4, 1, 3, 2], 50) == 2.5


@pytest.mark.asyncio
async def test_run_level_separates_complete_pipeline_from_http_responses():
    counts = {stage: 1 for stage in STAGES}
    payload = {
        "result": "Authentic",
        "reasons": [],
        "stageTimingsMs": {stage: 0.25 for stage in STAGES},
        "stageTimingCounts": counts,
    }

    def respond(_request):
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond)
    ) as client:
        summary, rows = await _run_level(
            client, "http://benchmark.test", {}, concurrency=2, request_count=3
        )

    assert summary["complete_pipeline_requests"] == 3
    assert summary["complete_pipeline_rate"] == 1
    assert summary["complete_pipeline_p95_ms"] is not None
    assert len(rows) == len(STAGES) + 1


@pytest.mark.asyncio
async def test_run_level_reports_partial_stage_samples_without_faking_latency(
    tmp_path,
):
    counts = {stage: 0 for stage in STAGES}
    counts["qr_decode"] = 1
    counts["chain_call"] = 1
    counts["ipfs_get"] = 1
    payload = {
        "result": "Inconclusive",
        "reasons": ["STORAGE_UNAVAILABLE"],
        "stageTimingsMs": {stage: 0.0 for stage in STAGES},
        "stageTimingCounts": counts,
    }

    def respond(_request):
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond)
    ) as client:
        summary, rows = await _run_level(
            client, "http://benchmark.test", {}, concurrency=1, request_count=1
        )

    assert summary["complete_pipeline_requests"] == 0
    assert summary["complete_pipeline_p95_ms"] is None
    assert summary["missing_stage_samples"] == 3
    assert rows[-1]["samples"] == 0
    assert rows[-1]["p95_ms"] is None
    table_path = tmp_path / "latency.tex"
    _write_latex(table_path, rows, [summary])
    assert "n/a" in table_path.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_run_level_counts_transport_errors_instead_of_dropping_attempts():
    def disconnect(request):
        raise httpx.ReadError("connection closed", request=request)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(disconnect)
    ) as client:
        summary, rows = await _run_level(
            client, "http://benchmark.test", {}, concurrency=1, request_count=2
        )

    assert summary["requests"] == 2
    assert summary["throughput_rps"] == 0
    assert summary["transport_error_counts"] == {"ReadError": 2}
    assert rows[0]["samples"] == 2


def test_real_throughput_ceiling_uses_gas_per_transaction():
    result = real_throughput_ceiling(421_503)
    assert result["transactions_per_block"] == pytest.approx(
        60_000_000 / 421_503
    )
    assert result["transactions_per_second"] == pytest.approx(
        60_000_000 / 421_503 / 12
    )


def test_manufacturer_registration_rtc_uses_supplied_project_gas():
    result = real_throughput_ceiling(162_911)
    assert result["transactions_per_second"] == pytest.approx(
        60_000_000 / 162_911 / 12
    )


@pytest.mark.parametrize(
    "values",
    [
        (0, 60_000_000, 12),
        (421_131, 0, 12),
        (421_131, 60_000_000, 0),
    ],
)
def test_real_throughput_ceiling_rejects_nonpositive_inputs(values):
    with pytest.raises(ValueError):
        real_throughput_ceiling(*values)
