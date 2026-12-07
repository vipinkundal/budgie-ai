"""SQLite persistence, exact duplicate reporting and resumable audit runs."""

import os
import sqlite3
import stat
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from tempfile import TemporaryDirectory

from filelock import FileLock

from .audit import (PROCESSING_VERSION, WAV_SUFFIXES, AuditSettings, Recording, file_signature,
                    inspect_wav, wav_paths)

APPLICATION_ID = 0x42444731  # BDG1
SCHEMA_VERSION = 1
RECORDING_FIELDS = tuple(field.name for field in fields(Recording))

SCHEMA = f"""
BEGIN;
PRAGMA application_id = {APPLICATION_ID};
PRAGMA user_version = {SCHEMA_VERSION};
CREATE TABLE files (
    input_root TEXT NOT NULL,
    source_path TEXT NOT NULL,
    file_size_bytes INTEGER,
    mtime_ns INTEGER,
    ctime_ns INTEGER,
    device_id TEXT,
    file_identity TEXT,
    sha256 TEXT,
    container TEXT,
    subtype TEXT,
    codec TEXT,
    bit_depth INTEGER,
    sample_rate INTEGER,
    channels INTEGER,
    frame_count INTEGER,
    duration_seconds REAL,
    peak_dbfs REAL,
    rms_dbfs REAL,
    clipping_ratio REAL,
    silence_ratio REAL,
    status TEXT NOT NULL CHECK(status IN ('ok', 'unsupported', 'corrupt', 'unreadable')),
    error TEXT,
    processing_version TEXT NOT NULL,
    settings_json TEXT NOT NULL,
    PRIMARY KEY (input_root, source_path)
) WITHOUT ROWID;
CREATE INDEX files_content ON files (input_root, sha256, source_path) WHERE sha256 IS NOT NULL;
CREATE VIEW recordings AS
SELECT files.*, sha256 AS recording_id,
       CASE WHEN sha256 IS NOT NULL THEN (
           SELECT first.source_path FROM files AS first
           WHERE first.input_root = files.input_root AND first.sha256 = files.sha256
             AND first.source_path < files.source_path
           ORDER BY first.source_path LIMIT 1
       ) END AS duplicate_of
FROM files;
COMMIT;
"""

UPSERT = f"""
INSERT INTO files (input_root, {', '.join(RECORDING_FIELDS)}, processing_version, settings_json)
VALUES (:input_root, {', '.join(':' + name for name in RECORDING_FIELDS)},
        :processing_version, :settings_json)
ON CONFLICT (input_root, source_path) DO UPDATE SET
    {', '.join(f'{name} = excluded.{name}' for name in RECORDING_FIELDS if name != 'source_path')},
    processing_version = excluded.processing_version, settings_json = excluded.settings_json
"""


@dataclass
class AuditSummary:
    total: int
    ok: int
    exact_duplicates: int
    cached: int


def checked_output(manifest: Path, root: Path) -> Path:
    output = manifest.resolve()
    if output.is_relative_to(root):
        raise ValueError("Put the SQLite manifest outside the input archive")
    if output.suffix.lower() not in {".sqlite", ".sqlite3", ".db"}:
        raise ValueError("Manifest must use a .sqlite, .sqlite3 or .db extension")
    for suffix in ("", ".lock", "-journal", "-wal", "-shm"):
        path = output.with_name(output.name + suffix)
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            raise ValueError(f"Manifest and sidecars must be regular, unlinked files: {path}")
    return output


def check_existing_manifest(output: Path) -> None:
    if output.exists():
        with output.open("rb") as stream:
            header = stream.read(100)
        if (len(header) != 100 or header[:16] != b"SQLite format 3\0"
                or int.from_bytes(header[68:72], "big") != APPLICATION_ID):
            raise ValueError(f"Existing file is not a BudgieAI manifest: {output}")


def cached_result(db: sqlite3.Connection, root_key: str, path: Path, source: str,
                  settings_json: str) -> Recording | None:
    cached = db.execute(
        f"SELECT {', '.join(RECORDING_FIELDS)} FROM files "
        "WHERE input_root = ? AND source_path = ? AND status = 'ok' "
        "AND processing_version = ? AND settings_json = ?",
        (root_key, source, PROCESSING_VERSION, settings_json),
    ).fetchone()
    if cached is None:
        return None
    try:
        info = path.lstat()
    except OSError:
        return None
    cached_signature = (cached["file_size_bytes"], cached["mtime_ns"], cached["ctime_ns"],
                        cached["device_id"], cached["file_identity"])
    if stat.S_ISREG(info.st_mode) and file_signature(info) == cached_signature:
        return Recording(**dict(cached))
    return None


def run_audit(input_path: Path, manifest: Path, settings: AuditSettings, *, force: bool = False,
              progress: Callable[[Recording, bool], None] | None = None) -> AuditSummary:
    input_path.lstat()
    single_file = not input_path.is_dir()
    if single_file and input_path.suffix.lower() not in WAV_SUFFIXES:
        raise ValueError(f"Input must be a WAV file or a directory: {input_path}")
    root = (input_path.parent if single_file else input_path).resolve(strict=True)
    paths = (root / input_path.name,) if single_file else wav_paths(root)
    output = checked_output(manifest, root)
    output.parent.mkdir(parents=True, exist_ok=True)
    root_key = os.path.normcase(str(root))
    settings_json = settings.signature()
    with FileLock(str(output) + ".lock", timeout=0):
        check_existing_manifest(output)
        if not output.exists():
            # Publish the database only after initialization commits, so a first-run
            # interruption cannot leave an empty manifest at the requested path.
            with TemporaryDirectory(dir=output.parent, prefix=".budgie-init-") as temporary:
                staged = Path(temporary) / "audit.sqlite"
                with closing(sqlite3.connect(staged)) as db:
                    db.executescript(SCHEMA)
                staged.rename(output)
        with closing(sqlite3.connect(output)) as db:
            db.row_factory = sqlite3.Row
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise ValueError(f"Unsupported manifest schema version: {output}")
            db.execute("CREATE TEMP TABLE seen (source_path TEXT PRIMARY KEY) WITHOUT ROWID")
            reused = 0
            for path in paths:
                source = path.relative_to(root).as_posix()
                result = None if force else cached_result(db, root_key, path, source, settings_json)
                was_cached = result is not None
                if result is None:
                    result = inspect_wav(path, source, settings)
                with db:
                    db.execute("INSERT INTO seen VALUES (?)", (source,))
                    if was_cached:
                        reused += 1
                    else:
                        db.execute(UPSERT, {**asdict(result), "input_root": root_key,
                                           "processing_version": PROCESSING_VERSION,
                                           "settings_json": settings_json})
                if progress is not None:
                    progress(result, was_cached)

            with db:
                if not single_file:
                    db.execute("DELETE FROM files WHERE input_root = ? AND source_path NOT IN "
                               "(SELECT source_path FROM seen)", (root_key,))
            if single_file:
                total, ok, duplicates = db.execute(
                    "SELECT count(*), count(CASE status WHEN 'ok' THEN 1 END), count(duplicate_of) "
                    "FROM recordings WHERE input_root = ? AND source_path = ?",
                    (root_key, input_path.name),
                ).fetchone()
                return AuditSummary(total, ok, duplicates, reused)
            total, ok, duplicates = db.execute(
                "SELECT count(*), count(CASE status WHEN 'ok' THEN 1 END), "
                "count(sha256) - count(DISTINCT sha256) FROM files WHERE input_root = ?",
                (root_key,),
            ).fetchone()
    return AuditSummary(total, ok, duplicates, reused)
