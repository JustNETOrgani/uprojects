# Clone and binding experiments (section 12.6)

The experiments use the fixed seed `126` and 100 repetitions per scenario.
Clone orders are shuffled with `random.Random(seed)`. Rate intervals use
two-sided 95% Wilson intervals; mean scan-index intervals use a t interval over
the repetitions. The CSV stores the mean and interval bounds for each metric,
and the LaTeX table is generated from the same rows.

For S1 and S5, clone detection counts `Suspicious` or `Counterfeit`. Results
report both the rate across all clone scans and the rate after the first full
scan. This distinguishes the inherent first-scan limitation from later-scan
detection. Time to detection is the 1-based scan index of the first flagged
clone, conditional on a clone being detected. Misclassification includes all
scans, including the genuine product. For legitimate rescans, strict false
positives count every non-`Authentic` result; the unexpected false-positive rate
excludes the expected `Suspicious` result carrying `ALREADY_ACTIVATED`.

The supplied paper tables include a QR-only clone-before-genuine limitation
(S7) omitted from the formatted guide list. They specify 10 concurrent scans
in S3, while the guide's text requires 50; both sizes are measured here. The
retailer experiment (S8) follows the guide: record-only checks on 20 products
before each product's first full verification.

## Results

The experiment output files are
`backend/backend/app/eval/data/clone_experiments.csv` and
`backend/backend/app/eval/data/clone_experiments.tex`.

For S1, the reported overall clone detection rate counts `Suspicious` or
`Counterfeit` among all clone scans. The first scan is inherently
indistinguishable, so detection after the first full scan is also reported.
The first-detection index is conditional on a clone being detected.

| S1: distinct locations | k | Clone detection, all scans (95% CI) | Detection after first (95% CI) | Counterfeit after first (95% CI) | Misclassified scans incl. genuine (95% CI) | First detection index (95% CI) |
|---|---:|---:|---:|---:|---:|---:|
| Clone | 2 | 69.0% (62.3–75.0) | 100.0% (97.3–100) | 48.6% (40.4–56.8) | 41.3% (35.9–47.0) | 2.29 (2.20–2.38) |
| Clone | 5 | 82.4% (78.8–85.5) | 100.0% (99.1–100) | 80.8% (76.7–84.3) | 29.3% (25.8–33.1) | 2.21 (2.13–2.29) |
| Clone | 10 | 90.4% (88.4–92.1) | 100.0% (99.6–100) | 90.5% (88.4–92.2) | 17.5% (15.3–19.8) | 2.14 (2.07–2.21) |

| S5: spoofed location | k | Clone detection, all scans (95% CI) | Detection after first (95% CI) | Counterfeit after first (95% CI) | Misclassified scans incl. genuine (95% CI) | First detection index (95% CI) |
|---|---:|---:|---:|---:|---:|---:|
| All scans report the genuine geohash | 2 | 69.0% (62.3–75.0) | 100.0% (97.3–100) | 0.0% (0.0–2.7) | 41.3% (35.9–47.0) | 2.29 (2.20–2.38) |
| All scans report the genuine geohash | 5 | 82.4% (78.8–85.5) | 100.0% (99.1–100) | 0.0% (0.0–0.9) | 29.3% (25.8–33.1) | 2.21 (2.13–2.29) |
| All scans report the genuine geohash | 10 | 90.4% (88.4–92.1) | 100.0% (99.6–100) | 0.0% (0.0–0.4) | 17.5% (15.3–19.8) | 2.14 (2.07–2.21) |

The clone and spoofed-location runs use paired random orders. Under the guide's
detection definition (`Suspicious` or `Counterfeit`), spoofing did not reduce
later-scan flagging: activation still marks every subsequent scan
`Suspicious`. It did eliminate the stronger `Counterfeit` verdict, which
normally arises from distinct locations. The all-clone rates include the
undetectable first clone scan when that scan happens to be first.

| S2: legitimate rescans | Strict false-positive rate (95% CI) | Expected activation warnings (95% CI) | Unexpected false-positive rate (95% CI) |
|---|---:|---:|---:|
| m=2 | 50.0% (43.1–56.9) | 100.0% (96.3–100) | 0.0% (0.0–1.9) |
| m=5 | 80.0% (76.3–83.3) | 100.0% (99.0–100) | 0.0% (0.0–0.8) |

The strict rate counts every non-`Authentic` result. Every subsequent
same-owner scan was `Suspicious` with `ALREADY_ACTIVATED`, so the unexpected
false-positive rate was zero.

| Scenario | Repetitions | Result |
|---|---:|---|
| S3, 10 concurrent scans | 100 | Exactly one `Authentic` in every run; all others had `ALREADY_ACTIVATED`. |
| Guide concurrency check, 50 concurrent scans | 100 | Exactly one `Authentic` in every run; all others had `ALREADY_ACTIVATED`. |
| S4, QR A attached to product B's record | 100 | All rejected with `SECRET_MISMATCH`. |
| S6, used signature replay | 100 | All transactions reverted on Hardhat. |
| S6, expired deadline | 100 | All transactions reverted on Hardhat. |
| S6, wrong chain ID | 100 | All transactions reverted on Hardhat. |
| S6, wrong contract | 100 | All transactions reverted on Hardhat. |
| S7, clone scanned before genuine item | 100 | Clone was accepted first and the later genuine scan was flagged with `ALREADY_ACTIVATED` in every run. |
| S8, 20 record-only units then full scans | 100 | All retailer checks were `RecordValid`, wrote no scan-log rows, and all following first full scans were `Authentic`. |

Each 100/100 rate has a 95% Wilson interval of 96.3–100%. The remaining
per-metric means, sample counts, and interval bounds are in the CSV. Important
interpretations:

- Random-order clone scans measure both false acceptance on the first scan and
  detection after activation. S7 deliberately scans a clone first; the clone
  is accepted, and the genuine scan is subsequently flagged with
  `ALREADY_ACTIVATED`.
- Legitimate repeated scans remain `Authentic` on the first scan, then produce
  the expected `Suspicious`/`ALREADY_ACTIVATED` warning. The strict FPR counts
  those warnings; the unexpected FPR does not.
- Spoofed-location scans still trigger the activation warning after the first
  scan. If the result is counted exactly as specified (`Suspicious` or
  `Counterfeit`), flagging therefore remains high; the separate
  `clone_counterfeit_rate_after_first` shows that no stronger `Counterfeit`
  verdict was reached.
- Concurrent scans assert exactly one `Authentic` result and require
  `ALREADY_ACTIVATED` on every other result. Registration replay, expiration,
  wrong-chain and wrong-contract attacks are submitted to isolated Hardhat and
  must all revert.
- Record-only retailer checks must return `RecordValid`, write no scan-log
  entries, and leave all 20 following first full scans `Authentic`.

## Reproduction

From `backend/backend`, with the smart-contract dependencies installed:

```bash
python -m app.eval.clone_experiments
```

The script uses the isolated Hardhat node for S6 and writes the two result
tables to `app/eval/data/`.
