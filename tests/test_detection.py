import json

import numpy as np
import pytest
import soundfile as sf

from budgie_ai.audit import AuditSettings
from budgie_ai.cli import main
from budgie_ai.preprocessing.detect import detect_file
from budgie_ai.storage import run_audit


def test_detect_keeps_original_timestamps_across_batches_and_stereo_channels(tmp_path, capsys):
    raw = tmp_path / "raw"
    nested = raw / "nested"
    nested.mkdir(parents=True)
    source = nested / "fixture.wav"
    rate = 8000
    audio = np.zeros((6 * rate, 2))
    for start, end in ((4.94, 5.08), (5.84, 6.0)):
        left, right = round(start * rate), round(end * rate)
        audio[left:right, 1] = 0.5 * np.sin(2 * np.pi * 2500 * np.arange(right - left) / rate)
    sf.write(source, audio, rate)
    original = source.read_bytes()
    manifest = tmp_path / "audit.sqlite"
    output = tmp_path / "candidates.jsonl"
    run_audit(raw, manifest, AuditSettings())

    assert main(["detect", "--input", str(source), "--manifest", str(manifest),
                 "--output", str(output)]) == 0
    assert "Candidate events: 2" in capsys.readouterr().out
    result = output.read_bytes()
    metadata, first, second = map(json.loads, result.splitlines())
    assert metadata["sample_rate"] == rate
    assert first["start_seconds"] == pytest.approx(4.94, abs=0.02)
    assert first["end_seconds"] == pytest.approx(5.08, abs=0.02)
    assert second["context_end_frame"] == 6 * rate
    assert first["recording_id"] == metadata["recording_id"]
    assert first["review_status"] == "pending"
    assert detect_file(source, manifest, output) == 2
    assert output.read_bytes() == result
    assert source.read_bytes() == original

    sf.write(source, audio[:rate], rate)
    with pytest.raises(ValueError, match="Run the WAV audit"):
        detect_file(source, manifest, output)
    assert output.read_bytes() == result


def test_detect_records_silent_fixture_with_no_candidates(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    source = raw / "silent.wav"
    sf.write(source, np.zeros(800), 8000)
    manifest = tmp_path / "audit.sqlite"
    output = tmp_path / "candidates.jsonl"
    run_audit(source, manifest, AuditSettings())
    assert detect_file(source, manifest, output) == 0
    assert len(output.read_text().splitlines()) == 1
