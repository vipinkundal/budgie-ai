import json
import sqlite3
from contextlib import closing

import numpy as np
import pytest
import soundfile as sf

from budgie_ai.audit import AuditSettings
from budgie_ai.preprocessing.detect import detect_file
from budgie_ai.preprocessing.sample import sample_batch
from budgie_ai.storage import run_audit


def test_review_batch_deduplicates_pcm_from_distinct_source_files(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    first, second = raw / "a.wav", raw / "b.wav"
    sf.write(first, np.zeros(16000), 8000)
    second.write_bytes(first.read_bytes() + b"trailing metadata")
    original = {path: path.read_bytes() for path in (first, second)}
    audit = tmp_path / "audit.sqlite"
    assert run_audit(raw, audit, AuditSettings()).exact_duplicates == 0

    with closing(sqlite3.connect(audit)) as db:
        source_rows = db.execute("SELECT source_path, recording_id FROM recordings ORDER BY source_path").fetchall()
    recordings = []
    for name, recording_id in source_rows:
        candidates = tmp_path / f"{name}.jsonl"
        detect_file(raw / name, audit, candidates)
        recordings.append({"recording_id": recording_id, "candidate_file": str(candidates)})
    index = tmp_path / "index.json"
    index.write_text(json.dumps({"audit_manifest": str(audit), "recordings": recordings}), encoding="utf-8")

    prohibited = raw / "new" / "review"
    with pytest.raises(ValueError, match="outside the source archive"):
        sample_batch(index, prohibited)
    assert not prohibited.parent.exists()
    output = tmp_path / "review"
    assert sample_batch(index, output) == (1, 1)
    clip, = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert (clip["source_path"], clip["start_frame"], clip["end_frame"], clip["label"]) == (
        first.name, 0, 16000, None,
    )
    assert sf.info(output / clip["file"]).frames == 16000
    assert all(path.read_bytes() == contents for path, contents in original.items())
