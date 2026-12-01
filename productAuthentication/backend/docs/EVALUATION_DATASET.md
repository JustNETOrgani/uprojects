# Synthetic dataset evaluation (section 12.2)

## Method

The supplied paper tables are the authoritative case definitions for this
evaluation, rather than the different attack-class list in the implementation
guide. Five datasets were generated with seeds 11, 22, 33, 44 and 55. Each has
3,200 cases:

| Category | Cases per seed |
|---|---:|
| Genuine first full checks (G1) | 1,000 |
| Genuine owner rescans (G2) | 200 |
| Genuine retailer checks (G3) | 200 |
| Verification attacks (A1-A6', A7b, A8a, A10-A12) | 1,300 |
| Storage outages (A13) | 100 |
| Registration attacks (A6, A7a, A8b, A9) | 400 |

The attack classes are authored synthetic scenarios, not a random sample of
real-world counterfeits. Verification uses the actual pipeline with in-memory
chain, storage and scan-history fixtures, not a live RPC, IPFS network or
database. The A5 and A6' records deliberately model inconsistent chain state
for defence-in-depth tests; they are not claimed to be registrable on the
contract. Synthetic ciphertext, keys, signatures and label secrets are for
testing only, not production use.

Each A10 group has 100 cases for each of 2, 5 and 10 locations. Cases inject a
prefix of earlier scans and evaluate one clone scan, with the position cycled
through the locations. All A10 cases are labelled counterfeit, including a
clone scanned first. This is a fixed synthetic construction; the sequential
clone experiments in section 12.6 are separate.

For each seed, a fresh contract was deployed on an isolated local Hardhat node.
The 400 registration attacks were sent as transactions and checked using mined
receipt status. The A6 cases split evenly between an unregistered manufacturer
and a wrong signing key; A7a between suspended and revoked manufacturers; A8b
between existing and skipped product IDs; and A9 evenly among replay, expired
deadline, wrong chain and wrong contract. Replay resubmits an actual previously
accepted registration; the contract can reject it at its product-ID check
before reaching the nonce check. No running deployment was modified.

## Results

For the confusion matrix, only `Authentic` is accepted. `Suspicious` and
`Counterfeit` are treated as not accepted. The 200 retailer checks, 100 outage
cases and 400 registration attacks are reported separately. ROC-AUC uses the
risk index (hard-gate failures score zero); the score is not a probability.

| Metric | Min | Median | Max |
|---|---:|---:|---:|
| Precision | 0.9259 | 0.9259 | 0.9259 |
| Recall | 0.8333 | 0.8333 | 0.8333 |
| F1 | 0.8772 | 0.8772 | 0.8772 |
| False acceptance rate | 0.0615 | 0.0615 | 0.0615 |
| False rejection rate | 0.1667 | 0.1667 | 0.1667 |
| ROC-AUC | 0.9577 | 0.9577 | 0.9577 |

Each seed produced 1,000 true acceptances, 80 false acceptances, 200 false
rejections and 1,220 true rejections. All 200 false rejections were genuine
rescans, returned as `Suspicious` with `ALREADY_ACTIVATED`. All 80 false
acceptances were first-scanned clones in A10: before any scan is recorded, a
copied valid label cannot be distinguished from the genuine item. The other
220 A10 cases were 80 `Suspicious` and 140 `Counterfeit`.

Per seed, all 200 retailer checks returned `RecordValid` without logging or a
receipt; all 100 outage cases returned `Inconclusive` without a score or log
entry; and all 400 registration-attack transactions reverted. Thus, across
five seeds, the respective totals were 1,000, 500 and 2,000.

The metrics have zero spread because the seeds change synthetic keys, secrets
and record content while the group sizes, scan positions and attack
constructions are fixed. The five identical results are **not** evidence of
statistical stability or real-world accuracy. An author-constructed dataset
primarily demonstrates behavior for the scenarios it explicitly models.

## Reproduction and artifacts

From `backend/backend`, install the normal backend requirements and the
evaluation-only accelerator, then run:

```bash
python -m pip install -r requirements.txt -r app/eval/requirements.txt
python -m app.eval.run_dataset
```

Hardhat dependencies and a compiled contract artifact must already exist in
`backend/smart-contracts`. The script starts and stops its own Hardhat node,
deploys a fresh contract for each seed and writes results under
`backend/backend/app/eval/data/`. It does not use the configured live contract.

The JSONL datasets include all inputs and the JSONL outcome files contain each
case's result and cached penalty signals. `metrics.csv` and `metric_spread.csv`
contain the numerical results; `metrics.tex` and `metric_spread.tex` are LaTeX
tables. Section 12.4 can regenerate `metrics.csv` and `metrics.tex` from saved
outcomes with `python -m app.eval.metrics`. `verification_groups.csv` and
`registration_groups.csv` give group-level outcomes. `run_info.json` records
the environment. The measured contract artifact had SHA-256
`678b44a9cb3a7fa32d819a81a49c19f4ece6458919f79f7a3ec3aeaa6a0d5413`.
The run used Python 3.12.10, web3.py 7.13.0, eth-account 0.13.6 and coincurve
21.0.0 on Windows; it was performed on 2026-11-28.
