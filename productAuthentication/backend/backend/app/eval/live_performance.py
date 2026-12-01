from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import statistics
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.verification.timing import STAGES

DATA_DIR = Path(__file__).parent / "data"
ITERATIONS = 10
ENDPOINT_ITERATIONS = 5
CONCURRENT_USERS = 5
REQUESTS_PER_USER = 3


def stats(values: list[float]) -> dict[str, float | int | None]:
    return {
        "samples": len(values),
        "average": statistics.mean(values) if values else None,
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "median": statistics.median(values) if values else None,
    }


async def measure(
    client: httpx.AsyncClient, method: str, url: str, *,
    payload: dict[str, Any] | None = None, verification: bool = False,
) -> dict[str, Any]:
    start = time.perf_counter()
    try:
        response = await client.request(
            method, url, json=payload,
            headers={"X-Benchmark-Stage-Timings": "1"} if verification else None,
        )
    except httpx.TransportError as exc:
        return {
            "elapsed_seconds": time.perf_counter() - start,
            "status": None,
            "error": type(exc).__name__,
            "complete": False,
            "result": None,
            "reasons": [],
            "qr_decode_seconds": None,
        }
    elapsed = time.perf_counter() - start
    observation: dict[str, Any] = {
        "elapsed_seconds": elapsed,
        "status": response.status_code,
        "error": None,
        "complete": False,
        "result": None,
        "reasons": [],
        "qr_decode_seconds": None,
    }
    if not 200 <= response.status_code < 300 or not verification:
        return observation
    data = response.json()
    timings, counts = data.get("stageTimingsMs"), data.get("stageTimingCounts")
    if (
        not isinstance(timings, dict) or set(timings) != set(STAGES)
        or not isinstance(counts, dict) or set(counts) != set(STAGES)
    ):
        raise RuntimeError("Verification timing data missing; enable BENCHMARK_STAGE_TIMINGS in development")
    for stage in STAGES:
        value, count = timings[stage], counts[stage]
        if (
            not isinstance(value, (int, float)) or not math.isfinite(value)
            or value < 0 or not isinstance(count, int) or count < 0
        ):
            raise RuntimeError(f"Invalid timing for {stage}")
    if not isinstance(data.get("result"), str) or not isinstance(data.get("reasons"), list):
        raise RuntimeError("Invalid verification result")
    observation["result"] = data["result"]
    observation["reasons"] = data["reasons"]
    observation["complete"] = all(counts[stage] > 0 for stage in STAGES)
    if counts["qr_decode"]:
        observation["qr_decode_seconds"] = timings["qr_decode"] / 1000
    return observation


def summarize(samples: list[dict[str, Any]], *, complete_only: bool = False) -> dict[str, Any]:
    http_successes = [
        sample for sample in samples
        if sample["status"] is not None and 200 <= sample["status"] < 300
    ]
    good = [sample for sample in http_successes if not complete_only or sample["complete"]]
    return {
        **stats([sample["elapsed_seconds"] for sample in good]),
        "http_2xx_timing": stats([sample["elapsed_seconds"] for sample in http_successes]),
        "total_requests": len(samples),
        "http_2xx": len(http_successes),
        "complete_pipeline_requests": sum(sample["complete"] for sample in samples),
        "http_status_counts": dict(Counter(
            str(sample["status"]) for sample in samples if sample["status"] is not None
        )),
        "transport_error_counts": dict(Counter(
            sample["error"] for sample in samples if sample["error"] is not None
        )),
        "result_counts": dict(Counter(
            sample["result"] for sample in samples if sample["result"] is not None
        )),
        "reason_counts": dict(Counter(
            reason for sample in samples for reason in sample["reasons"]
        )),
        "raw_requests": samples,
    }


def show_sample(label: str, sample: dict[str, Any]) -> None:
    if sample["error"]:
        detail = f"transport error: {sample['error']}"
    else:
        detail = f"HTTP {sample['status']}"
        if sample["result"] is not None:
            detail += f", {sample['result']}, complete={sample['complete']}"
    print(f"  {label}: {sample['elapsed_seconds']:.3f}s ({detail})", flush=True)


async def run(
    client: httpx.AsyncClient, base_url: str, qr_id: str, qr_secret: str,
    verifier: str, *, iterations: int = ITERATIONS,
    endpoint_iterations: int = ENDPOINT_ITERATIONS,
    users: int = CONCURRENT_USERS, requests_per_user: int = REQUESTS_PER_USER,
) -> dict[str, Any]:
    if min(iterations, endpoint_iterations, users, requests_per_user) < 1:
        raise ValueError("Iteration and concurrency counts must be positive")
    base = base_url.rstrip("/")
    payload = {
        "qr_id": qr_id, "qr_secret": qr_secret, "verifier": verifier,
        "mode": "full", "lat": 0.0, "lon": 0.0,
    }
    url = f"{base}/api/v1/verify"

    async def verify_sample() -> dict[str, Any]:
        return await measure(client, "POST", url, payload=payload, verification=True)

    print("Testing Verification Latency...", flush=True)
    verification = []
    for index in range(iterations):
        sample = await verify_sample()
        verification.append(sample)
        show_sample(f"Test {index + 1}/{iterations}", sample)

    print("Testing QR Code Processing (instrumented decode stage)...", flush=True)
    qr_requests = []
    for index in range(iterations):
        sample = await verify_sample()
        qr_requests.append(sample)
        show_sample(f"QR test {index + 1}/{iterations}", sample)
    qr_values = [sample["qr_decode_seconds"] for sample in qr_requests
                 if sample["qr_decode_seconds"] is not None]

    print("Testing API Endpoints Performance...", flush=True)
    endpoints = {}
    for method, path in (
        ("GET", "/api/v1/products/"),
        ("GET", "/api/v1/analytics/overview"),
        ("POST", "/api/v1/verify"),
    ):
        samples = []
        for index in range(endpoint_iterations):
            is_verification = method == "POST"
            sample = await measure(
                client, method, base + path,
                payload=payload if is_verification else None,
                verification=is_verification,
            )
            samples.append(sample)
            show_sample(f"{method} {path} {index + 1}/{endpoint_iterations}", sample)
        endpoints[f"{method} {path}"] = summarize(
            samples, complete_only=(method == "POST")
        )

    print(f"Testing Concurrent Load ({users} users, {requests_per_user} requests each)...", flush=True)
    async def simulate_user(user: int) -> list[dict[str, Any]]:
        samples = []
        for index in range(requests_per_user):
            sample = await verify_sample()
            samples.append(sample)
            show_sample(f"User {user}, request {index + 1}/{requests_per_user}", sample)
        return samples

    started = time.perf_counter()
    groups = await asyncio.gather(*(simulate_user(index + 1) for index in range(users)))
    wall_seconds = time.perf_counter() - started
    load = summarize([sample for group in groups for sample in group], complete_only=True)
    load.update({
        "concurrent_users": users,
        "requests_per_user": requests_per_user,
        "wall_seconds": wall_seconds,
        "complete_pipeline_per_second": load["complete_pipeline_requests"] / wall_seconds,
    })
    return {
        "metadata": {
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "api_host": urlsplit(base_url).hostname,
            "verification_endpoint": "/api/v1/verify",
            "note": "Repeated full scans of one product; verdicts can become Suspicious or Counterfeit.",
        },
        "verification_latency": summarize(verification, complete_only=True),
        "qr_processing": {
            **stats(qr_values),
            "total_requests": len(qr_requests),
            "request_outcomes": summarize(qr_requests),
            "complete_request_timing": summarize(qr_requests, complete_only=True),
            "raw_decode_seconds": qr_values,
        },
        "api_endpoints": endpoints,
        "concurrent_load": load,
    }


def format_report(results: dict[str, Any]) -> str:
    def timing(row: dict[str, Any], precision: int = 3) -> str:
        def display(value: float | None) -> str:
            return "n/a" if value is None else f"{value:.{precision}f}s"
        return (
            f"Average: {display(row['average'])}, Min: {display(row['min'])}, "
            f"Max: {display(row['max'])}, Median: {display(row['median'])}"
        )

    verification, qr, load = (
        results["verification_latency"], results["qr_processing"], results["concurrent_load"]
    )
    qr_http = qr["complete_request_timing"]
    lines = [
        "PERFORMANCE TESTING REPORT", "=" * 50, "",
        "Verification Latency (complete pipelines only):",
        f"  {timing(verification)}",
        f"  Complete: {verification['complete_pipeline_requests']}/{verification['total_requests']}; "
        f"HTTP 2xx: {verification['http_2xx']}/{verification['total_requests']}",
        f"  Verdicts: {verification['result_counts']}; errors: {verification['transport_error_counts']}",
        "  Mean target < 3s: " + (
            "NOT EVALUABLE" if verification["average"] is None
            else "MET" if verification["average"] < 3.0 else "NOT MET"
        ) + " (complete samples only)",
        "",
        "QR Code Processing:",
        f"  Full verification requests: {timing(qr_http)} "
        f"(complete: {qr_http['complete_pipeline_requests']}/{qr_http['total_requests']})",
        "  Mean full-request target < 0.4s: " + (
            "NOT EVALUABLE" if qr_http["average"] is None
            else "MET" if qr_http["average"] < 0.4 else "NOT MET"
        ) + " (complete samples only)",
        f"  Instrumented decode stage: {timing(qr, precision=6)} "
        f"(stage samples: {qr['samples']}/{qr['total_requests']})",
        "",
        "API Endpoints Performance:",
    ]
    for endpoint, row in results["api_endpoints"].items():
        scope = "complete pipeline" if endpoint.startswith("POST") else "HTTP 2xx"
        lines.append(f"  {endpoint} ({scope}): {timing(row)}; "
                     f"HTTP 2xx={row['http_2xx']}/{row['total_requests']}, "
                     f"errors={row['transport_error_counts']}, statuses={row['http_status_counts']}")
    lines.extend([
        "",
        "Concurrent Load Performance:",
        f"  Users: {load['concurrent_users']}; requests/user: {load['requests_per_user']}; "
        f"total: {load['total_requests']}",
        f"  Complete pipelines: {load['complete_pipeline_requests']}/{load['total_requests']}; "
        f"HTTP 2xx: {load['http_2xx']}/{load['total_requests']}",
        f"  {timing(load)} (complete pipelines only)",
        f"  {timing(load['http_2xx_timing'])} (all HTTP 2xx, including Inconclusive)",
        f"  Wall time: {load['wall_seconds']:.3f}s; "
        f"complete pipeline throughput: {load['complete_pipeline_per_second']:.3f}/s",
        f"  Verdicts: {load['result_counts']}; reasons: {load['reason_counts']}; "
        f"errors: {load['transport_error_counts']}",
        "",
        "Overall Assessment:",
        "  Mean targets use completed samples only; report completion counts separately.",
        "  A completed pipeline or HTTP 2xx does not imply an Authentic verdict.",
    ])
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run an isolated live verification performance test")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args()
    qr_id = os.environ.get("BENCH_QR_ID")
    qr_secret = os.environ.get("BENCH_QR_SECRET")
    if not qr_id or not qr_secret:
        parser.error("Set BENCH_QR_ID and BENCH_QR_SECRET for an isolated test product")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    token = os.environ.get("BENCH_BEARER_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    output = args.output or DATA_DIR / (
        "live_performance_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".json"
    )
    if output.exists():
        parser.error(f"Output already exists: {output}")

    async def execute() -> dict[str, Any]:
        async with httpx.AsyncClient(headers=headers, timeout=args.timeout) as client:
            return await run(
                client, args.base_url, qr_id, qr_secret,
                os.environ.get("BENCH_VERIFIER", "live-performance-evaluation"),
            )

    results = asyncio.run(execute())
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as destination:
        json.dump(results, destination, indent=2)
        destination.write("\n")
    print("\n" + format_report(results))
    print(f"\nResults saved to: {output}")


if __name__ == "__main__":
    main()
