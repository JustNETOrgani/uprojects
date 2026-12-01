# Verification latency and throughput (section 12.7)

`backend/backend/app/eval/bench_latency.py` sends full-mode requests to a running
FastAPI instance using `httpx.AsyncClient`. The default run performs five
unreported warm-up requests, then 200 measured requests at each concurrency
level: 1, 5, 10, 25, and 50. It records attempted-request p50/p95/p99 latency,
HTTP response and 2xx throughput, complete-pipeline throughput, result/reason
counts, and p50/p95/p99 for each instrumented stage. `latency.csv`, `latency.tex`, and
`latency_run_info.json` are generated in `backend/backend/app/eval/data/`.

The stage-timing response is opt-in and development-only. Start the local API
with `APP_ENV=development` and `BENCHMARK_STAGE_TIMINGS=true`; benchmark requests send
`X-Benchmark-Stage-Timings: 1`. With the setting disabled (the default), a
timing request is rejected; production rejects it even if the setting is
accidentally enabled. Ordinary verification responses are unchanged.
Stage definitions are:

| Stage | Measured work |
|---|---|
| QR decode | Decode the visible ID and secret codes. |
| Chain call | All synchronous contract reads during verification. |
| IPFS get | Fetch the content-addressed object, verify its digest, and parse it. |
| Hash/signature checks | Metadata and secret checks, EIP-712 signature verification, and scan receipt signing; chain-read time is excluded. |
| Scoring | Duplicate, date, pattern and state signals plus the final decision; chain-read time is excluded. |
| Scan-log write | Atomic append and prior-scan lookup. |

Per-request stage invocation counts distinguish a complete pipeline execution
from an early `Inconclusive` response. Attempt latency includes requests that
end in transport errors, timed through the failure; HTTP response throughput
includes all HTTP statuses, 2xx throughput is reported separately, and
transport failures are counted by type. Complete-pipeline throughput counts
only 2xx responses that ran every stage. This makes local storage failures and
connection resets visible instead of dropping them or treating them as
successful full verifications. Repeated requests use the same test product,
so later responses can be `Suspicious` or `Counterfeit`; the experiment measures
performance, not verdict accuracy.

## Measured results

The run used a synthetic product on an isolated Hardhat node, a temporary scan
log, and local Kubo only (no external pin nodes or gateways). It attempted 200
requests at each concurrency, after five warm-ups. Results are from the
generated `latency_run_info.json`; `latency.csv` and `latency.tex` contain the
full latency and stage percentiles. It ran on Windows 11 with Python 3.12.10 on
2026-11-28 UTC.

| Concurrency | HTTP responses / 200 | Transport errors | Results (Inconclusive / Suspicious / Counterfeit) | HTTP p50 / p95 / p99 (ms) | Complete pipelines / 200; p95 (ms) | HTTP responses/s | Complete pipelines/s | 3s p95 target |
|---:|---:|---|---|---:|---:|---:|---:|:---:|
| 1 | 200 | 0 | 13 / 179 / 8 | 1,417.2 / 2,078.8 / 2,436.4 | 187; 1,889.7 | 0.664 | 0.621 | Met |
| 5 | 198 | 2 ReadError | 195 / 3 / 0 | 5,736.9 / 8,333.2 / 10,412.9 | 3; 10,790.9 | 0.804 | 0.012 | Missed |
| 10 | 176 | 24 ReadError | 169 / 7 / 0 | 9,616.5 / 17,563.5 / 21,817.6 | 7; 19,232.3 | 0.815 | 0.032 | Missed |
| 25 | 188 | 12 ReadError | 184 / 4 / 0 | 26,497.9 / 45,651.2 / 54,195.4 | 4; 39,856.2 | 0.820 | 0.017 | Missed |
| 50 | 185 | 11 ReadError, 4 ReadTimeout | 183 / 2 / 0 | 47,527.1 / 121,830.7 / 159,999.9 | 2; 75,517.8 | 0.770 | 0.008 | Missed |

HTTP latency percentiles include attempts that ended in transport errors;
response counts and errors are reported separately. Complete-pipeline p95 is
computed only from requests that reached every stage, so the high-concurrency
figures have very small samples (2–7 requests) and should be treated as
indicative, not stable percentile estimates. The 3-second target was met only
at concurrency 1. At concurrency 5 and above, local IPFS availability
dominated: 169–195 HTTP responses per level were `Inconclusive` with
`STORAGE_UNAVAILABLE`, and 2–24 requests per level ended in transport errors.
HTTP responses/s remained below 0.83, while complete-pipeline throughput fell
from 0.621/s at concurrency 1 to 0.008/s at concurrency 50. This is a measured
limitation of the local test setup and should not be interpreted as Ethereum
scan throughput.

The stage p95 values below are milliseconds; each cell includes the number of
samples. Hash/signature, scoring, and scan-log stages ran only for complete
pipelines, which explains their small sample counts at higher concurrency.

| Concurrency | QR decode | Chain call | IPFS get | Hash/signature | Scoring | Scan-log write |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 0.030 (n=200) | 128.579 (n=200) | 1,998.335 (n=200) | 12.057 (n=187) | 15.728 (n=187) | 15.389 (n=187) |
| 5 | 0.048 (n=198) | 34.285 (n=198) | 4,753.018 (n=198) | 7.758 (n=3) | 13.085 (n=3) | 12.595 (n=3) |
| 10 | 0.046 (n=176) | 68.840 (n=176) | 7,247.057 (n=176) | 10.316 (n=7) | 17.414 (n=7) | 16.829 (n=7) |
| 25 | 0.052 (n=188) | 58.873 (n=188) | 12,807.057 (n=188) | 12.982 (n=4) | 42.643 (n=4) | 42.047 (n=4) |
| 50 | 0.050 (n=185) | 47.171 (n=185) | 12,448.248 (n=185) | 9.060 (n=2) | 13.213 (n=2) | 12.613 (n=2) |

## Ethereum mainnet gas-based throughput ceiling

The attached reference gives a mainnet block gas limit of 60,000,000 gas and a
12-second block time. Using the current project gas costs supplied for this
evaluation:

```text
RTC = (block_gas_limit / gas_per_transaction) / block_time
Manufacturer registration:
    = (60,000,000 / 162,911) / 12
    = 30.6916 registrations per second

Product registration:
    = (60,000,000 / 421,503) / 12
    = 11.8623 registrations per second
```

The continuous formula gives 368.30 manufacturer registrations and 142.35
product registrations per block; whole-transaction packing allows at most 368
and 142 respectively (30.6667 and 11.8333 transactions/s at 12 seconds/block).
These are gas-derived upper bounds, not observed Ethereum mainnet throughput;
actual capacity depends on transaction gas and block utilization.

The contract's `verifyProduct` method is `view`, and the backend invokes it
through `eth_call`, so product scans do not consume mined-transaction gas or
block gas capacity. The RTC figures above apply to the two state-changing
registration operations, not the HTTP verification pipeline. Scan throughput
is measured directly by the HTTP benchmark and also depends on RPC, IPFS, and
scan-log service capacity.

## Reproducing the benchmark

Run the API against local Hardhat and IPFS with benchmark timing enabled. Set a
valid test product's split QR codes in the environment (the secret is not
written to the result files), then run from `backend/backend`:

```powershell
$env:BENCH_QR_ID = "PA1:<test-product-id>"
$env:BENCH_QR_SECRET = "PS1:<test-product-secret>"
python -m app.eval.bench_latency --base-url http://127.0.0.1:8000
```

Use an isolated test product and scan log for evaluation so the measured scans
do not alter production or shared experiment data. The RTC uses the supplied
project gas figures and does not submit transactions to Ethereum mainnet.

## Performance report from saved results

From `backend/backend`, print a report resembling the older simple performance
test and save `app\eval\data\performance_report.json`:

```powershell
python -m app.eval.report_performance
```

Use `--concurrency` to select the baseline (default 1), `--data-dir` to select
the benchmark files, and `--output` for another JSON destination. This only
reads the saved evaluation; it does not rerun the tests. The saved files lack
raw latency samples, so means, minima, maxima and the original mean-based
targets cannot be evaluated. HTTP attempt percentiles, complete-pipeline p95,
stage medians, counts and throughput are reported separately. The QR
measurement is the instrumented decode stage, not the old script's full HTTP
request. Endpoints other than verification were not measured.

## Live simple performance test

`python -m app.eval.live_performance` runs a separate live test and writes a
new timestamped JSON file under `app\eval\data`; it does not overwrite existing
evaluation results. Use an isolated development API with
`BENCHMARK_STAGE_TIMINGS=true`, a test product and temporary scan log. Set
`BENCH_QR_ID`, `BENCH_QR_SECRET`, and `BENCH_BEARER_TOKEN` in the environment;
the token is required for products and analytics endpoints. Use `--base-url`
to select the API. Full verification scans change scan history, so never use
this against a shared or production product.

The test performs 10 full verifications, 10 separate instrumented QR-decode
requests, 5 requests to each of products, analytics, and the current
verification endpoint, then 5 concurrent users with 3 sequential requests
each. It prints per-request progress and a report, and saves raw measurements,
status/error and verdict counts, means, minima, maxima and medians. HTTP 2xx
counts, complete-pipeline counts and verdicts are distinct. Verification and
load timing statistics distinguish complete pipelines from all HTTP 2xx
responses. QR statistics show both the full verification request and the
instrumented decode stage. The 3 s verification and 0.4 s QR-request mean
targets apply to complete-pipeline samples only and must not be interpreted
without their completion counts.

The run on 2026-11-29 UTC used a temporary Hardhat deployment, synthetic
product, temporary SQLite database and scan log, and local-only IPFS. The
background scan-log publisher was disabled for the isolated fixture. Products
and analytics were measured using an authenticated test consumer against the
temporary, otherwise empty application database. The run is not representative
of a populated deployment. Repeated verification used the same product and
therefore produced activation and burst warnings.

The 10 serial verifications all completed, averaging 1.588 s. The separate
QR-test requests all completed, averaging 1.504 s end-to-end; the measured QR
decode stage averaged 0.000015 s. All five requests to each of products,
analytics and verification returned HTTP 200, with means of 0.031, 0.040 and
1.544 s respectively. During the 5-user, 3-requests-per-user load test, all
15 responses were HTTP 200, but only one completed the full pipeline; the
other 14 were `Inconclusive` with `STORAGE_UNAVAILABLE`. The mean of all HTTP
responses was 7.128 s; the single complete request took 2.866 s. A mean based
on one complete request is not a reliable load-performance estimate.

The original raw run is `app\eval\data\live_performance_20261129T023702442443Z.json`;
`app\eval\data\live_performance_20261129T023702442443Z_report.json` adds
HTTP-response and complete-request summaries calculated from those same
saved samples. Neither file changes the earlier Section 12.7 results.
