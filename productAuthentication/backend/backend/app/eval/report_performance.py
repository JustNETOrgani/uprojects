from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"


def load_performance(data_dir: Path, concurrency: int = 1) -> dict:
    with (data_dir / "latency_run_info.json").open(encoding="utf-8") as source:
        run = json.load(source)
    with (data_dir / "latency.csv").open(encoding="utf-8", newline="") as source:
        stages = list(csv.DictReader(source))

    levels = run["levels"]
    selected = [level for level in levels if level["concurrency"] == concurrency]
    if len(selected) != 1:
        raise ValueError(f"Expected one benchmark level for concurrency {concurrency}")
    baseline = selected[0]
    qr_rows = [
        row for row in stages
        if int(row["concurrency"]) == concurrency and row["stage"] == "qr_decode"
    ]
    if len(qr_rows) != 1:
        raise ValueError(f"Expected one QR timing row for concurrency {concurrency}")
    qr = qr_rows[0]
    if int(qr["requests"]) != baseline["requests"]:
        raise ValueError("QR timing and benchmark request counts do not match")

    def stage_seconds(key: str) -> float | None:
        return float(qr[key]) / 1000 if qr[key] else None

    def summarize_level(level: dict) -> dict:
        requests = level["requests"]
        if requests <= 0:
            raise ValueError("Benchmark request count must be positive")
        status_counts = level["response_status_counts"]
        responses = sum(status_counts.values())
        http_2xx = sum(
            count for status, count in status_counts.items()
            if 200 <= int(status) < 300
        )
        errors = sum(level["transport_error_counts"].values())
        if responses + errors != requests:
            raise ValueError("HTTP responses and transport errors do not match requests")
        completed = level["complete_pipeline_requests"]
        if not 0 <= completed <= http_2xx:
            raise ValueError("Complete pipeline count exceeds successful HTTP responses")
        p95 = level["complete_pipeline_p95_ms"]
        if (p95 is None) != (completed == 0):
            raise ValueError("Full-pipeline p95 and completion count are inconsistent")
        return {
            "concurrency": level["concurrency"],
            "total_requests": requests,
            "http_2xx": http_2xx,
            "http_status_counts": status_counts,
            "transport_error_counts": level["transport_error_counts"],
            "complete_pipeline_requests": completed,
            "storage_unavailable": level["reason_counts"].get("STORAGE_UNAVAILABLE", 0),
            "average_seconds": None,
            "min_seconds": None,
            "max_seconds": None,
            "median_seconds": level["http_p50_ms"] / 1000,
            "p95_seconds": level["http_p95_ms"] / 1000,
            "p99_seconds": level["http_p99_ms"] / 1000,
            "complete_pipeline_p95_seconds": p95 / 1000 if p95 is not None else None,
            "http_responses_per_second": level["throughput_rps"],
            "complete_pipeline_per_second": level["complete_pipeline_throughput_rps"],
        }

    return {
        "source": {
            "created_at_utc": run["created_at_utc"],
            "baseline_concurrency": concurrency,
            "latency_target_p95_seconds": run["latency_target_p95_ms"] / 1000,
        },
        "verification_latency": summarize_level(baseline),
        "qr_processing": {
            "description": "Instrumented QR decode stage, not total QR request latency",
            "samples": int(qr["samples"]),
            "average_seconds": None,
            "min_seconds": None,
            "max_seconds": None,
            "median_seconds": stage_seconds("p50_ms"),
            "p95_seconds": stage_seconds("p95_ms"),
            "p99_seconds": stage_seconds("p99_ms"),
            "legacy_mean_target_seconds": 0.4,
        },
        "api_endpoints": {
            "measured": "POST /api/v1/verify",
            "other_endpoints": "Not measured in the saved latency evaluation",
        },
        "concurrent_load": [summarize_level(level) for level in levels],
    }


def format_report(results: dict) -> str:
    source = results["source"]
    baseline = results["verification_latency"]
    qr = results["qr_processing"]
    target = source["latency_target_p95_seconds"]
    full_p95 = baseline["complete_pipeline_p95_seconds"]
    if full_p95 is None:
        target_status = "NOT EVALUABLE (no complete pipeline samples)"
    else:
        target_status = "MET" if full_p95 <= target else "NOT MET"
    qr_median = "n/a" if qr["median_seconds"] is None else f"{qr['median_seconds']:.6f}s"
    lines = [
        "PERFORMANCE TESTING REPORT",
        "=" * 50,
        f"Saved benchmark: {source['created_at_utc']}; "
        f"baseline concurrency: {source['baseline_concurrency']}",
        "",
        "Verification Latency:",
        "  Average: n/a; Min: n/a; Max: n/a (raw samples not saved)",
        f"  HTTP attempt median: {baseline['median_seconds']:.3f}s; "
        f"p95: {baseline['p95_seconds']:.3f}s; p99: {baseline['p99_seconds']:.3f}s",
        f"  HTTP 2xx: {baseline['http_2xx']}/{baseline['total_requests']}; "
        f"complete pipeline: {baseline['complete_pipeline_requests']}/{baseline['total_requests']}",
        f"  Full-pipeline p95: {'n/a' if full_p95 is None else f'{full_p95:.3f}s'} "
        f"(target <= {target:.3f}s): {target_status}",
        "  Original mean-latency target: NOT EVALUABLE (mean not saved)",
        "",
        "QR Code Processing:",
        "  Average: n/a; Min: n/a; Max: n/a (raw samples not saved)",
        f"  Instrumented decode median: {qr_median}; stage samples: {qr['samples']}",
        f"  Original mean target < {qr['legacy_mean_target_seconds']:.3f}s: "
        "NOT EVALUABLE (mean not saved)",
        "  Decode stage timing is not the original script's total request timing.",
        "",
        "API Endpoints Performance:",
        f"  {results['api_endpoints']['measured']}: "
        f"HTTP response throughput {baseline['http_responses_per_second']:.3f}/s "
        f"at concurrency {source['baseline_concurrency']}",
        f"  Other endpoints: {results['api_endpoints']['other_endpoints']}",
        "",
        "Concurrent Load Performance:",
    ]
    for level in results["concurrent_load"]:
        p95 = level["complete_pipeline_p95_seconds"]
        full = "n/a" if p95 is None else f"{p95:.3f}s"
        lines.append(
            f"  Concurrency {level['concurrency']}: requests={level['total_requests']}, "
            f"HTTP 2xx={level['http_2xx']}, complete={level['complete_pipeline_requests']}, "
            f"attempt median={level['median_seconds']:.3f}s, full p95={full}, "
            f"full throughput={level['complete_pipeline_per_second']:.3f}/s, "
            f"storage unavailable={level['storage_unavailable']}, "
            f"transport errors={sum(level['transport_error_counts'].values())}"
        )
    lines.extend([
        "",
        "Overall Assessment:",
        f"  Baseline full-pipeline p95 target: {target_status}",
        "  Original two-test pass count: NOT EVALUABLE (means not saved).",
        "  HTTP attempt percentiles include transport failures. Full-pipeline p95 "
        "uses only completed requests and may have a small sample.",
        "  HTTP 2xx and complete pipelines do not imply an Authentic verdict.",
    ])
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Report saved verification performance")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--output", type=Path, default=DATA_DIR / "performance_report.json")
    args = parser.parse_args()
    if args.output.resolve() in {
        (args.data_dir / "latency.csv").resolve(),
        (args.data_dir / "latency_run_info.json").resolve(),
    }:
        parser.error("Output must not overwrite an evaluation input")
    results = load_performance(args.data_dir, args.concurrency)
    report = format_report(results)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(report)
    print(f"\nResults saved to: {args.output}")


if __name__ == "__main__":
    main()
