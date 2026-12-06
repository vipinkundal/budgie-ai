# BudgieAI

BudgieAI is a bioacoustics project for exploring recurring patterns in budgerigar recordings. The user-facing product targets Android first, with iOS planned for a later release.

The first v0.1 milestone inventories WAV files, checks their integrity, and records results in SQLite. This Python command-line tool runs locally for dataset preparation. Mobile app development is a separate milestone.

## Dataset audit setup on Windows

Use Python 3.11 or 3.12. Run these commands from the project directory in PowerShell. Use `-3.11` in the first command if that is your installed version.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
.\.venv\Scripts\python.exe -m pytest
```

## Run an audit

Point `--input` at the folder that already holds the original recordings. If you keep a local archive inside this project, use `data\raw`, which is ignored by Git along with all generated data. The scanner opens each source file in binary read mode and keeps audit output outside the archive. It walks subdirectories and recognizes `.wav` and `.wave` in any letter case. Linked directories are skipped, and linked WAV files are recorded as unsupported.

```powershell
.\.venv\Scripts\budgie-ai.exe audit --input 'D:\Recordings\Budgies' --config .\configs\audit.toml
```

The default output is `data\manifests\audit.sqlite`. Use `--manifest` to choose another database outside the archive. `--quiet` prints just the totals and manifest path. Per-file issues are recorded in SQLite and counted in the summary. An audit that finishes its inventory exits with `0` even if some files have issues. Operational errors exit with `1`, and an interrupted audit exits with `130`.

Rerun the same command to resume. Each file is committed separately. Successful rows are reused when file size, timestamps, file identity, scanner version, decoder version, and settings match. Issue rows are retried. Use `--force` to read and hash every file again, including any whose content may have changed with its metadata preserved. After a complete walk, paths that disappeared from that input root are removed from the manifest. Each manifest supports one active audit at a time.

## Read the manifest

Open the database locally in a SQLite browser or use Python's `sqlite3` module. Query the `recordings` view for metadata and duplicate flags. `source_path` is relative to `input_root`, and `recording_id` is the SHA-256 of the complete file when hashing succeeds. Exact duplicates share an ID. Each copy has its own row, and `duplicate_of` points to the first matching path in SQLite sort order within the same input root. Identical audio in files with different headers or metadata may have different hashes.

```sql
SELECT source_path, container, subtype, sample_rate, channels, bit_depth,
       duration_seconds, status, error, duplicate_of
FROM recordings
ORDER BY input_root, source_path;
```

The audit checks WAV headers and chunk boundaries, verifies linear PCM and float frame counts against the data size, and decodes in bounded blocks. It records corrupt, unsupported, and unreadable files. Some codec-specific damage can escape detection if the decoder accepts it. The manifest stores the decoder's container and subtype, a codec description, and the sample metadata available for that format.

## Quality metrics

The audit measures decoded samples at the original sample rate using full-scale amplitude `1.0`. The thresholds in `configs/audit.toml` are starting points for inspecting the archive.

| Field | Definition |
| --- | --- |
| `peak_dbfs` | `20 × log10(peak absolute sample)` across all channels. |
| `rms_dbfs` | `20 × log10(root mean square)` across all samples and channels. |
| `clipping_ratio` | Fraction of samples at or above the configured absolute amplitude threshold, `0.999` by default. It flags near-full-scale samples for inspection. |
| `silence_ratio` | Fraction of sample frames where every channel is at or below the configured amplitude threshold, `−60 dBFS` by default. A frame contains one sample per channel at the same instant. |

Zero-amplitude peak and RMS appear as SQL `NULL` because their dBFS value is negative infinity. For a successful silent file, `silence_ratio` is `1.0`. Files with missing or non-finite audio samples are flagged as corrupt. Metrics are computed over the full recording regardless of block size, subject to floating-point rounding.

Later v0.1 milestones cover Parquet export, derived audio and visual inspection, candidate event detection and extraction, and human review.
