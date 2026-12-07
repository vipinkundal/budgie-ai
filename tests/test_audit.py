import hashlib
import math
import sqlite3
import struct
import wave
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from filelock import FileLock, Timeout

from budgie_ai.audit import AuditSettings, inspect_wav
from budgie_ai.cli import main
from budgie_ai.storage import run_audit


def write_pcm(path: Path, samples: tuple[int, ...], channels: int = 1) -> None:
    with wave.open(str(path), "wb") as audio:
        audio.setparams((channels, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def rows(manifest: Path) -> dict[str, dict]:
    with closing(sqlite3.connect(manifest)) as db:
        db.row_factory = sqlite3.Row
        return {row["source_path"]: dict(row) for row in db.execute("SELECT * FROM recordings")}


def test_cli_inventory_reports_duplicates_and_preserves_sources(tmp_path, capsys):
    raw = tmp_path / "raw archive"
    (raw / "nested").mkdir(parents=True)
    first = raw / "a.WAV"
    write_pcm(first, (-32768, 0, 16384, -16384, 0, 0), channels=2)
    duplicate = raw / "nested" / "copy.wave"
    duplicate.write_bytes(first.read_bytes())
    (raw / "notes.txt").write_text("ignore", encoding="utf-8")
    manifest = tmp_path / "output" / "test.sqlite"
    config = tmp_path / "audit.toml"
    config.write_text("[audit]\nchunk_frames = 1\n", encoding="utf-8")
    originals = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in (first, duplicate)}

    assert main(["audit", "--input", str(raw), "--manifest", str(manifest),
                 "--config", str(config)]) == 0
    assert "Passed: 2 | Issues: 0 | Exact duplicates: 1 | Cached: 0" in capsys.readouterr().out
    recordings = rows(manifest)
    assert set(recordings) == {"a.WAV", "nested/copy.wave"}
    row = recordings["a.WAV"]
    assert row["recording_id"] == row["sha256"] == hashlib.sha256(originals[first][0]).hexdigest()
    assert row["duplicate_of"] is None
    assert recordings["nested/copy.wave"]["duplicate_of"] == "a.WAV"
    assert row["file_size_bytes"] == len(originals[first][0])
    assert row["container"] == "WAV"
    assert row["subtype"] == "PCM_16"
    assert row["codec"]
    assert (row["bit_depth"], row["channels"], row["sample_rate"], row["frame_count"]) == (16, 2, 8000, 3)
    assert row["duration_seconds"] == 3 / 8000
    assert row["peak_dbfs"] == 0
    assert row["rms_dbfs"] == pytest.approx(10 * math.log10(1.5 / 6))
    assert row["clipping_ratio"] == 1 / 6
    assert row["silence_ratio"] == 1 / 3
    assert all((path.read_bytes(), path.stat().st_mtime_ns) == state for path, state in originals.items())


def test_invalid_wavs_are_committed_and_silence_has_null_dbfs(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    valid = raw / "quiet.wav"
    write_pcm(valid, (0, 0, 0))
    original = valid.read_bytes()
    (raw / "copy.wav").write_bytes(original[:-2])
    (raw / "partial.wav").write_bytes(original[:4])
    (raw / "fake.wav").write_bytes(b"not an audio file\n")
    write_pcm(raw / "empty.wav", ())
    sf.write(raw / "nan.wav", np.array([0.0, np.nan]), 8000, subtype="FLOAT")
    manifest = tmp_path / "audit.db"

    summary = run_audit(raw, manifest, AuditSettings())
    records = rows(manifest)
    assert (summary.total, summary.ok, summary.exact_duplicates) == (6, 1, 0)
    assert records["quiet.wav"]["peak_dbfs"] is None
    assert records["quiet.wav"]["rms_dbfs"] is None
    assert records["quiet.wav"]["clipping_ratio"] == 0
    assert records["quiet.wav"]["silence_ratio"] == 1
    assert records["fake.wav"]["status"] == "unsupported"
    for name in ("copy.wav", "partial.wav", "empty.wav", "nan.wav"):
        assert records[name]["status"] == "corrupt"
        assert records[name]["sha256"] and records[name]["error"]


@pytest.mark.parametrize(("container", "subtype", "bits"), [
    ("WAV", "PCM_U8", 8), ("WAVEX", "PCM_24", 24), ("RF64", "FLOAT", 32),
])
def test_wav_formats(tmp_path, container, subtype, bits):
    path = tmp_path / "sample.wav"
    sf.write(path, np.array([0.0, 0.25, -0.5]), 48000, format=container, subtype=subtype)
    record = inspect_wav(path, path.name, AuditSettings(chunk_frames=2))
    assert record.status == "ok", record.error
    assert (record.container, record.subtype, record.bit_depth) == (container, subtype, bits)
    assert record.frame_count == 3


def test_partial_pcm_frame_is_rejected_even_if_container_fits(tmp_path):
    path = tmp_path / "sample.wav"
    write_pcm(path, (0, 0), channels=2)
    malformed = bytearray(path.read_bytes()[:-2])
    struct.pack_into("<I", malformed, 4, len(malformed) - 8)
    struct.pack_into("<I", malformed, 40, 2)
    path.write_bytes(malformed)
    record = inspect_wav(path, path.name, AuditSettings())
    assert record.status == "corrupt"
    assert "partial audio frame" in record.error


def test_resume_updates_changed_files_and_prunes_missing_paths_after_completion(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    first, second = raw / "a.wav", raw / "b.wav"
    write_pcm(first, (1,))
    write_pcm(second, (2,))
    manifest = tmp_path / "audit.sqlite"
    settings = AuditSettings()

    def interrupt(record, cached):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_audit(raw, manifest, settings, progress=interrupt)
    assert set(rows(manifest)) == {"a.wav"}
    assert run_audit(raw, manifest, settings).cached == 1
    before = rows(manifest)
    assert run_audit(raw, manifest, settings).cached == 2
    assert rows(manifest) == before
    assert run_audit(raw, manifest, settings, force=True).cached == 0
    assert run_audit(raw, manifest, AuditSettings(silence_dbfs=-40)).cached == 0
    assert run_audit(raw, manifest, settings).cached == 0

    second.unlink()
    write_pcm(first, (4, 2, 1))
    with pytest.raises(KeyboardInterrupt):
        run_audit(raw, manifest, settings, progress=interrupt)
    assert set(rows(manifest)) == {"a.wav", "b.wav"}
    assert run_audit(raw, manifest, settings).cached == 1
    after = rows(manifest)
    assert set(after) == {"a.wav"}
    assert after["a.wav"]["recording_id"] != before["a.wav"]["recording_id"]


def test_manifest_cannot_write_into_archive_or_reuse_an_unrelated_file(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    source = raw / "a.wav"
    write_pcm(source, (1,))
    contents = source.read_bytes()
    unrelated = tmp_path / "existing.sqlite"
    unrelated.write_bytes(contents)

    with pytest.raises(ValueError, match="outside"):
        run_audit(raw, source, AuditSettings())
    with pytest.raises(ValueError, match="not a BudgieAI manifest"):
        run_audit(raw, unrelated, AuditSettings())
    assert source.read_bytes() == unrelated.read_bytes() == contents


def test_two_audits_cannot_write_the_same_manifest(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    manifest = tmp_path / "audit.sqlite"
    with FileLock(str(manifest) + ".lock"):
        with pytest.raises(Timeout):
            run_audit(raw, manifest, AuditSettings())
    assert run_audit(raw, manifest, AuditSettings()).total == 0


def test_single_file_audit_does_not_scan_or_prune_other_paths(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    sample = raw / "sample.WAV"
    earlier = raw / "earlier.wave"
    untouched = raw / "unrelated.wav"
    write_pcm(sample, (123,))
    write_pcm(earlier, (456,))
    manifest = tmp_path / "sample-audit.sqlite"
    settings = AuditSettings()
    run_audit(earlier, manifest, settings)
    earlier.unlink()
    untouched.write_bytes(b"not a WAV")

    summary = run_audit(sample, manifest, settings)
    assert (summary.total, summary.ok, summary.cached) == (1, 1, 0)
    assert set(rows(manifest)) == {"earlier.wave", "sample.WAV"}
    assert run_audit(sample, manifest, settings).cached == 1
