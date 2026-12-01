# Reproducibility release

## Snapshot identity

`productAuthentication-reproducibility.zip` captures the current
`productAuthentication` worktree, including modified and untracked source files.
The base Git revision is `1a4ee2553b047a6dff4e1323743cbafe6d075d0e`, but that
commit alone does **not** contain the evaluated source. The archive contains a
per-file SHA-256 manifest; verify the archive with its adjacent `.sha256` file.
Environment files, dependency directories, databases, runtime state, generated
Hardhat artifacts/cache, and raw per-case JSONL datasets are excluded. The
saved aggregate evaluation and performance outputs are included.

## Toolchain and IPFS

| Component | Version/configuration |
|---|---|
| Node.js / npm | 24.22.1 / 11.19.1 (observed) |
| Python | 3.12.10, 64-bit; evaluation metadata records Windows 11 |
| Solidity | 0.8.24 (`pragma solidity 0.8.24`; matching Hardhat build metadata) |
| Hardhat | 2.26.3 (lockfile-resolved) |
| OpenZeppelin Contracts | 4.9.6 (lockfile-resolved) |
| Backend evaluation dependencies | web3.py 7.13.0, eth-account 0.13.6, coincurve 21.0.0, scikit-learn 1.9.1, Matplotlib 3.10.8 |
| IPFS/Kubo | Local API `http://127.0.0.1:5001`; observed Kubo 0.43.1, commit `acc53c093`, Go 1.26.5, Windows amd64. Kubo is not pinned by the project. |

Default backend storage settings are `PIN_NODES=[]`, public gateways
`https://ipfs.io` and `https://dweb.link`, a 2-second fetch budget, one retry,
and `REPLICATION_MIN=3`. The reported live/latency benchmarks used local Kubo
only, with no configured pin nodes or public gateways. This is a local
development configuration, not a redundant production deployment.

## Deployment and test accounts

The contract config pins the Hardhat chain ID to `1337`; the Solidity optimizer
is enabled for 200 runs. `scripts/deploy.js` deploys `AntiCounterfeit`, checks
deployer admin/certifier roles and deployed bytecode, then writes the resulting
contract address to local environment files. No deployment private key,
mnemonic, `.env`, or live deployment address is included in the archive.

Contract tests use ephemeral Hardhat signers for deployer, certifier,
manufacturer, and an unauthorized account. They do not use published account
private keys. Dataset registration tests deploy fresh contracts to isolated
Hardhat instances; verification uses in-process fake chain/storage fixtures.

From `backend/smart-contracts`:

```powershell
npm ci
npx hardhat compile
npm test
npx hardhat node
npx hardhat run scripts/deploy.js --network localhost
```

Configure RPC and account values privately for a real deployment; never put
secrets in the archive or source-control. For backend Python tests, from
`backend/backend`:

```powershell
python -m pip install -r requirements.txt -r app/eval/requirements.txt
python -m pytest ..\tests\test_contract_core_integration.py -q
```

The contract suite passed **14 tests**. The focused evaluation/workload suite
passed **30 tests, 1 skipped**. These are not a claim that the full backend
suite was run.

## Workloads and audit commands

Run Python modules from `backend/backend` after installing the requirements:

```powershell
python -m app.eval.run_dataset
python -m app.eval.sensitivity
python -m app.eval.ablation
python -m app.eval.clone_experiments
python -m app.eval.bench_latency
python -m app.eval.live_performance
```

The dataset workload uses seeds 11, 22, 33, 44, and 55 (3,200 cases per seed).
The latency workload performs five warmups and 200 requests at concurrency
1/5/10/25/50. Live performance uses 5 users × 3 requests for load testing.
`python -m app.pinaudit --output pin_audit.csv` checks/repairs configured IPFS
replicas. `python -m app.audit --help` documents receipt-equivocation and
publication-omission evidence checks; those commands require operator-supplied
addresses and evidence files.

The fresh Slither 0.11.6 scan (crytic-compile 0.4.2) analyzed 10 contracts
with 102 detectors and produced 16 findings. Fifteen findings map only to
OpenZeppelin dependency code; the sole project-source finding is an
informational pragma-range mismatch. The only High-impact item is Slither's
`solc-version` warning against OpenZeppelin's broad `^0.8.0` pragma; it does
not establish that the project used an affected compiler version (the project
build metadata confirms 0.8.24). The eight Medium findings also map only to
dependency code. See `slither_report_20261201.json` and
`slither_report_20261201.txt` for complete output. The JSON reports
`success: true` and no analysis error. Slither exits nonzero when findings
exist under its default pedantic fail threshold.

An older `smart-contracts/slither_report.json` is not part of this audit; its
source mappings point to a different project directory.

## Saved results

The `backend/backend/app/eval/data/` directory in the archive contains
`metrics.csv`, `metric_spread.csv`, `evaluation_report.json`, `latency.csv`,
`latency_run_info.json`, `performance_report.json`, clone/ablation/sensitivity
CSVs, and the saved live-performance JSON and terminal PNG. The per-case JSONL
inputs and outcomes are omitted; rerun `run_dataset` to regenerate them.

The synthetic verification evaluation reported TP=1,000, FP=80, FN=200,
TN=1,220 per seed; precision 0.9259, recall 0.8333, F1 0.8772, FAR 0.0615,
FRR 0.1667, and ROC-AUC 0.9577. The 80 false accepts were first-scanned
synthetic clones; the 200 false rejects were genuine rescans.

The saved live run's serial verification average was 1.711 seconds (10/10
complete). Its 5-user × 3-request load completed 2/15 verifications; 13 were
`Inconclusive` due to `STORAGE_UNAVAILABLE`. The latency run met the 3-second
full-pipeline p95 target only at concurrency 1; high-concurrency results were
limited by the local IPFS setup. See `docs/EVALUATION_DATASET.md` and
`docs/EVALUATION_LATENCY.md` for methodology and full tables.
