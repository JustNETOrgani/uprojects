import csv

import pytest

from app.eval.ablation import run
from app.eval.dataset import generate, write_jsonl


@pytest.mark.asyncio
async def test_ablation_writes_all_layers_and_class_detection_rates(tmp_path):
    samples = generate(6, 13, 17)
    data_dir = tmp_path / "input"
    output_dir = tmp_path / "output"
    write_jsonl(samples, data_dir / "dataset_seed_17.jsonl")

    rows = await run(data_dir, output_dir, [17])
    by_layer = {row["disabled_layer"]: row for row in rows}

    assert len(rows) == 11
    assert by_layer["none"]["n"] == 19
    assert by_layer["secret"]["wrong_secret_detection_rate"] == 0
    assert by_layer["chain"]["unknown_identifier_detection_rate"] == 0
    assert by_layer["ipfs"]["tampered_ipfs_blob_detection_rate"] == 0
    assert by_layer["consistency"]["metadata_mismatch_detection_rate"] == 0
    assert by_layer["signer"]["invalid_or_unregistered_signer_detection_rate"] == 0

    with (output_dir / "ablation.csv").open(encoding="utf-8", newline="") as source:
        saved = list(csv.DictReader(source))
    assert len(saved) == 11
    assert "wrong_secret_detection_rate" in saved[0]
    latex = (output_dir / "ablation.tex").read_text(encoding="utf-8")
    assert "Attack-class detection rates" in latex
    assert r"\%" in latex
