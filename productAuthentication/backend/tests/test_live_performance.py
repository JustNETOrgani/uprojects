import httpx
import pytest

from app.eval.live_performance import format_report, measure, run, summarize
from app.verification.timing import STAGES


@pytest.mark.asyncio
async def test_live_report_counts_errors_and_incomplete_verifications():
    calls = {"verify": 0}

    def handle(request):
        if request.url.path == "/api/v1/products/":
            return httpx.Response(403, json={"detail": "forbidden"})
        if request.url.path == "/api/v1/analytics/overview":
            return httpx.Response(200, json={})
        calls["verify"] += 1
        if calls["verify"] == 2:
            raise httpx.ReadError("reset", request=request)
        incomplete = calls["verify"] == 3
        counts = {stage: 1 for stage in STAGES}
        if incomplete:
            counts["scoring"] = 0
        return httpx.Response(200, json={
            "result": "Inconclusive" if incomplete else "Suspicious",
            "reasons": ["STORAGE_UNAVAILABLE"] if incomplete else [],
            "stageTimingsMs": {stage: 1.0 for stage in STAGES},
            "stageTimingCounts": counts,
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        results = await run(client, "http://test", "id", "secret", "tester",
                            iterations=3, endpoint_iterations=1, users=5, requests_per_user=3)
    verification = results["verification_latency"]
    assert verification["total_requests"] == 3
    assert verification["http_2xx"] == 2
    assert verification["complete_pipeline_requests"] == 1
    assert verification["samples"] == 1
    assert verification["transport_error_counts"] == {"ReadError": 1}
    assert verification["reason_counts"] == {"STORAGE_UNAVAILABLE": 1}
    assert results["qr_processing"]["average"] == pytest.approx(0.001)
    assert results["api_endpoints"]["GET /api/v1/products/"]["average"] is None
    assert results["concurrent_load"]["total_requests"] == 15
    assert "HTTP 2xx: 2/3" in format_report(results)


@pytest.mark.asyncio
async def test_missing_stage_timings_raises_instead_of_faking_success():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"result": "Authentic"}))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(RuntimeError, match="timing data missing"):
            await measure(client, "POST", "http://test/verify", verification=True)


def test_empty_success_sample_is_not_zero():
    result = summarize([{
        "elapsed_seconds": 1.0, "status": 503, "error": None, "complete": False,
        "result": None, "reasons": [], "qr_decode_seconds": None,
    }], complete_only=True)
    assert result["average"] is None
    assert result["http_status_counts"] == {"503": 1}
