# Classification metrics (section 12.4)

The evaluation metric implementation is `backend/backend/app/eval/metrics.py`.
It uses scikit-learn precision, recall, F1 and ROC-AUC; FAR and FRR use the
paper's explicit definitions. A prediction is accepted only when the pipeline
result is `Authentic`. `Suspicious` and `Counterfeit` count as not accepted.
ROC-AUC uses the uncalibrated pipeline score as risk-index points; hard-gate
failures retain score zero. `Inconclusive` results are excluded from these
metrics and counted separately. Unlabeled retailer-only cases are also
excluded.

On each of the five section 12.2 seeds, the evaluated confusion matrix was:

|  | Predicted accepted | Not accepted |
|---|---:|---:|
| Genuine | TP 1,000 | FN 200 |
| Counterfeit | FP 80 | TN 1,220 |

| Metric | Value |
|---|---:|
| Precision | 0.9259 |
| Recall | 0.8333 |
| F1 | 0.8772 |
| FAR | 0.0615 |
| FRR | 0.1667 |
| ROC-AUC | 0.9577 |
| Inconclusive (separate count) | 100 |

The confusion matrix has 2,500 labeled, conclusive full-mode cases. The
additional 100 outage cases per seed were Inconclusive and are not counted as
false positives or false negatives.

To calculate the metrics from existing section 12.2 outcomes without rerunning
the dataset or Hardhat deployment:

```bash
cd backend/backend
python -m pip install -r app/eval/requirements.txt
python -m app.eval.metrics
```

The command reads `app/eval/data/outcomes_seed_*.jsonl` and writes per-seed
`metrics.csv` and a LaTeX Min/Median/Max table at `metrics.tex`. The metric
function is also used by the dataset runner and section 12.3 sensitivity
analysis.

## ROC curve export

From `backend/backend`, after installing the evaluation requirements and
generating the section 12.2 outcomes:

```powershell
python -m app.eval.plot_roc --seed 11 --output app\eval\data\roc_curve.pdf
python -m app.eval.plot_roc --seed 11 --output app\eval\data\roc_curve.png
```

The script selects the same labeled, conclusive outcomes and scores as the
metrics calculation. It treats genuine products as the positive class and
draws the ROC curve and chance diagonal. The output format follows the file
extension; PDF is a scalable vector image suitable for LaTeX, while PNG is
exported at 300 dpi. Seed 11 is the default; `--data-dir` can select another
directory of saved outcomes. The five seeded datasets have identical
classification metrics due to their fixed synthetic scenario construction.

For example, load `graphicx` and use a path relative to the LaTeX document:

```latex
\includegraphics[width=\columnwidth]{../backend/app/eval/data/roc_curve.pdf}
```

## Combined evaluation report

To print the existing Section 12.2--12.7 results as a console report and save
them as JSON, run from `backend/backend`:

```powershell
python -m app.eval.report_results
```

The default JSON output is `app\eval\data\evaluation_report.json`. Use
`--data-dir` to select the saved evaluation inputs and `--output` to select a
different JSON destination. This command does not run experiments or contact
the API, blockchain, or IPFS. Missing input files are reported as errors.
