# Layer ablation evaluation (section 12.5)

The ablation reruns each saved verification sample with one of the ten
verification layers disabled, plus an unchanged baseline. Hard-gate and
soft-signal behavior is controlled by `VerificationConfig.disabled`; no
thresholds or penalties are refitted. Each row pools the five fixed section
12.2 seeds.

Precision, recall, F1, FAR, FRR and ROC-AUC follow section 12.4. A counterfeit
is detected when its result is `Suspicious` or `Counterfeit`. The CSV includes
one detection-rate column per labeled verification attack class. Retailer
record-only and registration-level cases are not verification attacks and are
excluded from those rates; unlabeled storage-outage cases remain separate from
the classification metrics.

For hard-gate ablations, the evaluation fixture supplies valid downstream
context when the disabled layer's synthetic input is malformed or unavailable:
QR syntax is normalized while a syntactically valid wrong secret is still
checked by the secret layer, a valid product record is used when the chain
lookup layer is disabled, and the original synthetic object is supplied when
the IPFS layer is disabled. Disabling consistency skips only the metadata
hash comparison while still parsing the public fields needed by later stages.
All other layers remain active.

## Results

The table pools 12,500 labeled, conclusive verification cases from five
seeds. The 500 storage-outage cases are reported separately as Inconclusive
when the IPFS layer is enabled.

| Configuration | Precision | Recall | F1 | FAR | FRR | ROC-AUC |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 0.9259 | 0.8333 | 0.8772 | 0.0615 | 0.1667 | 0.9577 |
| Disable QR | 0.8658 | 0.8333 | 0.8493 | 0.1192 | 0.1667 | 0.9240 |
| Disable IPFS | 0.8475 | 0.8333 | 0.8403 | 0.1385 | 0.1667 | 0.9128 |
| Disable chain | 0.8475 | 0.8333 | 0.8403 | 0.1385 | 0.1667 | 0.9128 |
| Disable consistency | 0.8475 | 0.8333 | 0.8403 | 0.1385 | 0.1667 | 0.9128 |
| Disable signer | 0.8475 | 0.8333 | 0.8403 | 0.1385 | 0.1667 | 0.9128 |
| Disable secret | 0.8475 | 0.8333 | 0.8403 | 0.1385 | 0.1667 | 0.9128 |
| Disable duplicate-batch signal | 0.8475 | 0.8333 | 0.8403 | 0.1385 | 0.1667 | 0.9128 |
| Disable pattern signal | 0.9259 | 0.8333 | 0.8772 | 0.0615 | 0.1667 | 0.9372 |
| Disable date signal | 0.9259 | 0.8333 | 0.8772 | 0.0615 | 0.1667 | 0.9577 |
| Disable state signal | 0.7692 | 1.0000 | 0.8696 | 0.2769 | 0.0000 | 0.8923 |

Baseline attack detection was 100% for every attack class except
`cloned_qr_multi_location` (73.3%). With its corresponding layer disabled,
the affected class rates were:

| Disabled layer | Affected attack class | Detection rate |
|---|---|---:|
| QR | `malformed_code` | 25.0% |
| IPFS | `tampered_ipfs_blob` | 0.0% |
| Chain | `unknown_identifier` | 0.0% |
| Consistency | `metadata_mismatch` | 0.0% |
| Signer | `invalid_or_unregistered_signer` | 0.0% |
| Secret | `wrong_secret` | 0.0% |
| Duplicate | `duplicate_batch` | 0.0% |
| Pattern | No class-rate change | — |
| Date | No class-rate change | — |
| State | `cloned_qr_multi_location` | 46.7% |
| State | `spoofed_location` | 0.0% |
| State | `under_review` | 0.0% |

Rates for attack classes not listed in a row remain at their baseline values.
Disabling the QR syntax layer leaves the semantic secret check enabled, which
is why one quarter of the malformed-code attacks remain detected. The
pattern-layer ablation leaves the class detection rates unchanged but lowers
ROC-AUC from 0.9577 to 0.9372. No generated sample triggers the date penalty,
so disabling the date signal leaves all metrics unchanged. Disabling IPFS also
removes the 500 unlabeled outage cases from the Inconclusive count because the
ablation fixture provides the original object to continue downstream checks.

These are results on the authored synthetic attack classes, not an estimate of
general real-world detection performance. Full metrics and all class-rate
columns are saved in `backend/backend/app/eval/data/ablation.csv`; the
corresponding LaTeX table is `backend/backend/app/eval/data/ablation.tex`.

Regenerate after section 12.2 has created the seeded datasets:

```bash
cd backend/backend
python -m app.eval.ablation
```

The script defaults to seeds 11, 22, 33, 44 and 55. `--seeds` and `--output-dir`
can be supplied to reproduce a smaller run or write results elsewhere.
