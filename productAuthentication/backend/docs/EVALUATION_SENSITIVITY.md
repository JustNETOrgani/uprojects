# Sensitivity and reliability evaluation (section 12.3)

## Method

Nothing was fitted. For each of five seeded datasets (seeds 11, 22, 33, 44 and
55), the pipeline was evaluated once and the four resulting soft-penalty
signals (`dup`, `pattern`, `date`, `state`) were cached. Hard-gate failures keep
their zero-score `Counterfeit` result in every configuration. `Inconclusive`
and record-only cases have no full-mode score and are excluded from these
classification metrics.

The one-at-a-time analysis scales each active penalty signal by 0.75 or 1.25,
rounds to the nearest integer (half up), and changes only one threshold at a
time by -5 or +5 points. The random analysis uses `random.Random(seed)` to draw
1,000 configurations per dataset seed: each penalty scale is uniform on
[0.75, 1.25], and each threshold shift is uniform on [-5, 5]. This gives 5,000
random configurations in total. The metrics below report min, median and max
over those configurations. The fixed thresholds are `tau_lo=40`, `tau_hi=80`.

The reliability table uses the score points, not a probability. It excludes
retailer and storage-outage cases and reports only scored, labeled full-mode
verification cases. No expected calibration error is calculated.

## Results

All one-at-a-time changes produced the same classification metrics as the
baseline. Across the 5,000 random configurations:

| Metric | Min | Median | Max |
|---|---:|---:|---:|
| Precision | 0.8696 | 0.9259 | 0.9259 |
| Recall | 0.8333 | 0.8333 | 1.0000 |
| F1 | 0.8772 | 0.8772 | 0.9302 |
| False acceptance rate | 0.0615 | 0.0615 | 0.1385 |
| False rejection rate | 0.0000 | 0.1667 | 0.1667 |
| ROC-AUC | 0.9577 | 0.9577 | 0.9577 |

ROC-AUC did not change because these perturbations preserved the ordering of
the discrete scores in the generated scenarios; the decision thresholds and
penalty magnitudes did change some verdicts.

| Risk-index band | Samples (five seeds) | Genuine | Genuine share |
|---|---:|---:|---:|
| [0,40) | 3,700 | 0 | 0.000 |
| [40,80) | 3,400 | 1,000 | 0.294 |
| [80,100] | 5,400 | 5,000 | 0.926 |

The identical reliability counts per seed reflect the fixed, authored group
sizes and scenario construction. These results test sensitivity on this
synthetic dataset; they are not a claim of calibrated risk probabilities or
general real-world performance.

## Reproduction and artifacts

Run section 12.2 first to generate outcomes with cached soft signals, then run
from `backend/backend`:

```bash
python -m app.eval.sensitivity
```

Outputs are written to `backend/backend/app/eval/data/`: `sensitivity.csv`
contains the per-seed one-at-a-time rows and all 5,000 random configurations;
`sensitivity_summary.csv` contains the summary values; `sensitivity.tex` is
the LaTeX table; `reliability.csv` contains per-seed and combined counts; and
`reliability.tex` is the combined LaTeX table.
