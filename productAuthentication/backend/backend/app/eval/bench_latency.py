from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import os
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.verification.timing import STAGES

BLOCK_GAS_LIMIT = 60_000_000
BLOCK_TIME_SECONDS = 12
MANUFACTURER_REGISTRATION_GAS = 162_911
PRODUCT_REGISTRATION_GAS = 421_503
DEFAULT_CONCURRENCY = (1, 5, 10, 25, 50)
BENCHMARK_HEADER = {"x-benchmark-stage-timings": "1"}
TARGET_P95_SECONDS = 3.0
DEFAULT_WARMUP_REQUESTS = 5
DATA_DIR = Path(__file__).parent / "data"


def percentile(values: list[float], percentile_value: float) -> float:
    if not values:
        raise ValueError("Cannot calculate a percentile from an empty sample")
    if not 0 <= percentile_value <= 100:
        raise ValueError("Percentile must be between 0 and 100")
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile_value / 100
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def real_throughput_ceiling(
    gas_per_transaction: int,
    block_gas_limit: int = BLOCK_GAS_LIMIT,
    block_time_seconds: int = BLOCK_TIME_SECONDS,
) -> dict[str, float]:
    if gas_per_transaction <= 0 or block_gas_limit <= 0 or block_time_seconds <= 0:
        raise ValueError("Gas and Ethereum block specifications must be positive")
    transactions_per_block = block_gas_limit / gas_per_transaction
    return {
        "transactions_per_block": transactions_per_block,
        "transactions_per_second": transactions_per_block / block_time_seconds,
    }


async def _run_level(
    client: httpx.AsyncClient,
    base_url: str,
    payload: dict[str, Any],
    concurrency: int,
    request_count: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    semaphore = asyncio.Semaphore(concurrency)
    latencies_ms: list[float] = []
    response_latencies_ms: list[float] = []
    complete_latencies_ms: list[float] = []
    stage_values: dict[str, list[float]] = {stage: [] for stage in STAGES}
    result_counts: dict[str, int] = {}
    reason_counts: dict[str, int] = {}
    response_status_counts: dict[str, int] = {}
    transport_error_counts: dict[str, int] = {}
    missing_stage_samples = 0
    complete_pipeline_requests = 0

    async def send_request() -> None:
        nonlocal complete_pipeline_requests, missing_stage_samples
        async with semaphore:
            started = time.perf_counter()
            try:
                response = await client.post(
                    f"{base_url.rstrip('/')}/api/v1/verify",
                    json=payload,
                    headers=BENCHMARK_HEADER,
                )
            except httpx.TransportError as exc:
                latencies_ms.append((time.perf_counter() - started) * 1000)
                error_name = type(exc).__name__
                transport_error_counts[error_name] = (
                    transport_error_counts.get(error_name, 0) + 1
                )
                return

            elapsed_ms = (time.perf_counter() - started) * 1000
            latencies_ms.append(elapsed_ms)
            response_latencies_ms.append(elapsed_ms)
            status_code = str(response.status_code)
            response_status_counts[status_code] = (
                response_status_counts.get(status_code, 0) + 1
            )
            if response.status_code >= 400:
                return
            data = response.json()
            timings = data.get("stageTimingsMs")
            timing_counts = data.get("stageTimingCounts")
            if (
                not isinstance(timings, dict)
                or set(timings) != set(STAGES)
                or not isinstance(timing_counts, dict)
                or set(timing_counts) != set(STAGES)
            ):
                raise RuntimeError(
                    "The verification API did not return all benchmark stage timings. "
                    "Enable BENCHMARK_STAGE_TIMINGS on the server."
                )
            complete = True
            for stage in STAGES:
                duration = timings[stage]
                count = timing_counts[stage]
                if (
                    not isinstance(duration, (int, float))
                    or not math.isfinite(duration)
                    or duration < 0
                    or not isinstance(count, int)
                    or count < 0
                ):
                    raise RuntimeError(f"Invalid timing returned for {stage}")
                if count:
                    stage_values[stage].append(float(duration))
                else:
                    missing_stage_samples += 1
                    complete = False
            if complete:
                complete_pipeline_requests += 1
                complete_latencies_ms.append(elapsed_ms)
            result = data.get("result")
            if not isinstance(result, str):
                raise RuntimeError("The verification API response has no result")
            result_counts[result] = result_counts.get(result, 0) + 1
            for reason in data.get("reasons", []):
                if isinstance(reason, str):
                    reason_counts[reason] = reason_counts.get(reason, 0) + 1

    started = time.perf_counter()
    await asyncio.gather(*(send_request() for _ in range(request_count)))
    elapsed_seconds = time.perf_counter() - started
    if len(latencies_ms) != request_count:
        raise RuntimeError(
            f"Expected {request_count} responses, received {len(latencies_ms)}"
        )

    summary = {
        "concurrency": concurrency,
        "requests": request_count,
        "elapsed_seconds": elapsed_seconds,
        "attempted_request_rps": request_count / elapsed_seconds,
        "throughput_rps": len(response_latencies_ms) / elapsed_seconds,
        "successful_http_response_rps": sum(
            count
            for code, count in response_status_counts.items()
            if 200 <= int(code) < 300
        ) / elapsed_seconds,
        "response_status_counts": response_status_counts,
        "transport_error_counts": transport_error_counts,
        "complete_pipeline_requests": complete_pipeline_requests,
        "complete_pipeline_rate": complete_pipeline_requests / request_count,
        "complete_pipeline_throughput_rps": (
            complete_pipeline_requests / elapsed_seconds
        ),
        "result_counts": result_counts,
        "reason_counts": reason_counts,
        "missing_stage_samples": missing_stage_samples,
        "http_p50_ms": percentile(latencies_ms, 50),
        "http_p95_ms": percentile(latencies_ms, 95),
        "http_p99_ms": percentile(latencies_ms, 99),
        "complete_pipeline_p95_ms": (
            percentile(complete_latencies_ms, 95)
            if complete_latencies_ms
            else None
        ),
    }
    rows = []
    stage_samples = {"http_request": latencies_ms, **stage_values}
    for stage, samples in stage_samples.items():
        rows.append(
            {
                "concurrency": concurrency,
                "requests": request_count,
                "stage": stage,
                "samples": len(samples),
                "p50_ms": percentile(samples, 50) if samples else None,
                "p95_ms": percentile(samples, 95) if samples else None,
                "p99_ms": percentile(samples, 99) if samples else None,
                "complete_pipeline_p95_ms": (
                    summary["complete_pipeline_p95_ms"]
                    if stage == "http_request"
                    else ""
                ),
                "throughput_rps": (
                    summary["throughput_rps"] if stage == "http_request" else ""
                ),
                "complete_pipeline_throughput_rps": (
                    summary["complete_pipeline_throughput_rps"]
                    if stage == "http_request"
                    else ""
                ),
                "complete_pipeline_p95_within_3s_target": (
                    summary["complete_pipeline_p95_ms"] is not None
                    and summary["complete_pipeline_p95_ms"]
                    <= TARGET_P95_SECONDS * 1000
                    if stage == "http_request"
                    else ""
                ),
            }
        )
    return summary, rows


async def run_benchmark(
    *,
    base_url: str,
    qr_id: str,
    qr_secret: str,
    verifier: str,
    output_dir: Path,
    requests_per_level: int = 200,
    concurrency_levels: tuple[int, ...] = DEFAULT_CONCURRENCY,
    warmup_requests: int = DEFAULT_WARMUP_REQUESTS,
    lat: float = 0.0,
    lon: float = 0.0,
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    if requests_per_level < 1:
        raise ValueError("requests_per_level must be positive")
    if warmup_requests < 0:
        raise ValueError("warmup_requests cannot be negative")
    if not concurrency_levels or any(level < 1 for level in concurrency_levels):
        raise ValueError("Every concurrency level must be positive")
    payload = {
        "qr_id": qr_id,
        "qr_secret": qr_secret,
        "verifier": verifier,
        "mode": "full",
        "lat": lat,
        "lon": lon,
    }
    limits = httpx.Limits(
        max_connections=max(concurrency_levels),
        max_keepalive_connections=max(concurrency_levels),
    )
    timeout = httpx.Timeout(timeout_seconds)
    summaries = []
    rows = []
    async with httpx.AsyncClient(limits=limits, timeout=timeout) as client:
        if warmup_requests:
            await _run_level(
                client, base_url, payload, 1, warmup_requests
            )
        for concurrency in concurrency_levels:
            summary, level_rows = await _run_level(
                client, base_url, payload, concurrency, requests_per_level
            )
            summaries.append(summary)
            rows.extend(level_rows)

    manufacturer_rtc = real_throughput_ceiling(
        MANUFACTURER_REGISTRATION_GAS
    )
    product_rtc = real_throughput_ceiling(PRODUCT_REGISTRATION_GAS)
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_csv(output_dir / "latency.csv", rows)
    _write_latex(output_dir / "latency.tex", rows, summaries)
    host = urlsplit(base_url).hostname
    run_info = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "python": sys.version,
        "platform": platform.platform(),
        "api_host": host,
        "requests_per_concurrency": requests_per_level,
        "warmup_requests": warmup_requests,
        "concurrency_levels": list(concurrency_levels),
        "latency_target_p95_ms": TARGET_P95_SECONDS * 1000,
        "levels": summaries,
        "ethereum_mainnet_reference": {
            "block_gas_limit": BLOCK_GAS_LIMIT,
            "block_time_seconds": BLOCK_TIME_SECONDS,
            "gas_cost_source": "Current project gas figures supplied for this evaluation",
            "manufacturer_registration_gas_per_tx": MANUFACTURER_REGISTRATION_GAS,
            "manufacturer_registration_rtc_transactions_per_block": manufacturer_rtc[
                "transactions_per_block"
            ],
            "manufacturer_registration_rtc_transactions_per_second": manufacturer_rtc[
                "transactions_per_second"
            ],
            "product_registration_gas_per_tx": PRODUCT_REGISTRATION_GAS,
            "product_registration_rtc_transactions_per_block": product_rtc[
                "transactions_per_block"
            ],
            "product_registration_rtc_transactions_per_second": product_rtc[
                "transactions_per_second"
            ],
            "verification_uses_mined_transaction": False,
        },
    }
    (output_dir / "latency_run_info.json").write_text(
        json.dumps(run_info, indent=2) + "\n", encoding="utf-8"
    )
    return run_info


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames = [
        "concurrency",
        "requests",
        "stage",
        "samples",
        "p50_ms",
        "p95_ms",
        "p99_ms",
        "complete_pipeline_p95_ms",
        "throughput_rps",
        "complete_pipeline_throughput_rps",
        "complete_pipeline_p95_within_3s_target",
    ]
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _write_latex(
    path: Path,
    rows: list[dict[str, Any]],
    summaries: list[dict[str, Any]],
) -> None:
    lines = [
        r"\begin{tabular}{rrrrrrrr}",
        r"Concurrency & Requests & p50 (ms) & p95 (ms) & p99 (ms) & Full-flow p95 (ms) & HTTP (req/s) & Full pipeline (req/s) \\",
        r"\hline",
    ]
    for item in summaries:
        complete_p95 = item["complete_pipeline_p95_ms"]
        complete_p95_text = (
            f"{complete_p95:.2f}" if complete_p95 is not None else "n/a"
        )
        lines.append(
            f"{item['concurrency']} & {item['requests']} & "
            f"{item['http_p50_ms']:.2f} & {item['http_p95_ms']:.2f} & "
            f"{item['http_p99_ms']:.2f} & {complete_p95_text} & "
            f"{item['throughput_rps']:.2f} & "
            f"{item['complete_pipeline_throughput_rps']:.2f} \\\\"
        )
    lines.extend(
        [
            r"\end{tabular}",
            "",
            r"\begin{tabular}{rlrrr}",
            r"Concurrency & Stage & p50 (ms) & p95 (ms) & p99 (ms) \\",
            r"\hline",
        ]
    )
    for row in rows:
        if row["stage"] == "http_request":
            continue
        stage_name = row["stage"].replace("_", r"\_")
        p50 = f"{row['p50_ms']:.3f}" if row["p50_ms"] is not None else "n/a"
        p95 = f"{row['p95_ms']:.3f}" if row["p95_ms"] is not None else "n/a"
        p99 = f"{row['p99_ms']:.3f}" if row["p99_ms"] is not None else "n/a"
        lines.append(
            f"{row['concurrency']} & {stage_name} & "
            f"{p50} & {p95} & {p99} \\\\"
        )
    lines.append(r"\end{tabular}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Benchmark full verification latency and Ethereum gas throughput"
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, default=DATA_DIR)
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--concurrency", type=int, nargs="+", default=DEFAULT_CONCURRENCY)
    parser.add_argument("--warmup", type=int, default=DEFAULT_WARMUP_REQUESTS)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--lat", type=float, default=0.0)
    parser.add_argument("--lon", type=float, default=0.0)
    args = parser.parse_args()
    if len(set(args.concurrency)) != len(args.concurrency):
        parser.error("concurrency levels must be unique")
    qr_id = os.environ.get("BENCH_QR_ID")
    qr_secret = os.environ.get("BENCH_QR_SECRET")
    verifier = os.environ.get(
        "BENCH_VERIFIER", "section-12.7-benchmark"
    )
    if not qr_id or not qr_secret:
        parser.error("Set BENCH_QR_ID and BENCH_QR_SECRET in the environment")
    results = asyncio.run(
        run_benchmark(
            base_url=args.base_url,
            qr_id=qr_id,
            qr_secret=qr_secret,
            verifier=verifier,
            output_dir=args.output,
            requests_per_level=args.requests,
            concurrency_levels=tuple(args.concurrency),
            warmup_requests=args.warmup,
            lat=args.lat,
            lon=args.lon,
            timeout_seconds=args.timeout,
        )
    )
    for item in results["levels"]:
        full_p95 = item["complete_pipeline_p95_ms"]
        full_p95_text = f"{full_p95:.1f}ms" if full_p95 is not None else "n/a"
        print(
            f"concurrency={item['concurrency']} requests={item['requests']} "
            f"p50={item['http_p50_ms']:.1f}ms "
            f"p95={item['http_p95_ms']:.1f}ms "
            f"p99={item['http_p99_ms']:.1f}ms "
            f"http={item['throughput_rps']:.2f} responses/s "
            f"full_pipeline={item['complete_pipeline_throughput_rps']:.2f} req/s "
            f"full_p95={full_p95_text} "
            f"results={item['result_counts']} "
            f"http_errors={item['transport_error_counts']}"
        )
    print(
        "Ethereum mainnet RTC (manufacturer registration): "
        f"{results['ethereum_mainnet_reference']['manufacturer_registration_rtc_transactions_per_second']:.2f} tx/s"
    )
    print(
        "Ethereum mainnet RTC (product registration): "
        f"{results['ethereum_mainnet_reference']['product_registration_rtc_transactions_per_second']:.2f} tx/s"
    )


if __name__ == "__main__":
    main()
