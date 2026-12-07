"""BudgieAI command-line entry point."""

import argparse
import sqlite3
import sys
import tomllib
from pathlib import Path

from filelock import Timeout
from soundfile import LibsndfileError

from .audit import AuditSettings, Recording
from .preprocessing.detect import detect_file
from .preprocessing.sample import sample_batch
from .preprocessing.train import train_review_batches
from .storage import run_audit


def print_progress(recording: Recording, cached: bool) -> None:
    status = "cached" if cached else recording.status
    detail = f" ({recording.error})" if recording.error else ""
    print(f"[{status}] {recording.source_path}{detail}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="budgie-ai")
    commands = parser.add_subparsers(dest="command", required=True)
    audit = commands.add_parser("audit", help="Inventory WAVs and write a SQLite manifest")
    audit.add_argument("--input", required=True, type=Path, help="Original WAV file or directory of WAVs")
    audit.add_argument("--manifest", type=Path, default=Path("data/manifests/audit.sqlite"))
    audit.add_argument("--config", type=Path, help="TOML audit settings")
    audit.add_argument("--force", action="store_true", help="Rehash and decode all inputs")
    audit.add_argument("--quiet", action="store_true", help="Print only the final summary")
    detect = commands.add_parser("detect", help="Find candidate events in one audited WAV")
    detect.add_argument("--input", required=True, type=Path, help="Original WAV file")
    detect.add_argument("--manifest", required=True, type=Path, help="Existing SQLite audit manifest")
    detect.add_argument("--output", required=True, type=Path, help="Destination JSONL file")
    sample = commands.add_parser("sample", help="Extract short clips for manual review")
    sample.add_argument("--index", required=True, type=Path, help="Candidate batch index JSON")
    sample.add_argument("--output", required=True, type=Path, help="New directory for review clips")
    train = commands.add_parser("train", help="Train a clip classifier from human-reviewed WAVs")
    train.add_argument("--review", required=True, type=Path, action="append",
                       help="Review text file beside the clips and manifest (repeat for more batches)")
    train.add_argument("--output", required=True, type=Path, help="New JSON model file")
    args = parser.parse_args(argv)

    try:
        if args.command == "train":
            model = train_review_batches(args.review, args.output)
            print(f"Training counts: {model['training_counts']}")
            print(f"Source-recording evaluation: {model['evaluation']}")
            print(f"Model: {args.output.resolve()}")
            return 0
        if args.command == "sample":
            count, duplicates = sample_batch(args.index, args.output)
            print(f"Review clips: {count} | Exact duplicate clips skipped: {duplicates} | Output: {args.output.resolve()}")
            return 0
        if args.command == "detect":
            count = detect_file(args.input, args.manifest, args.output)
            print(f"Candidate events: {count} | Output: {args.output.resolve()}")
            return 0
        if args.config:
            with args.config.open("rb") as stream:
                settings = AuditSettings(**tomllib.load(stream).get("audit", {}))
        else:
            settings = AuditSettings()
        summary = run_audit(args.input, args.manifest, settings, force=args.force,
                            progress=None if args.quiet else print_progress)
    except (OSError, sqlite3.Error, LibsndfileError, ValueError, TypeError, Timeout) as error:
        print(f"{args.command.capitalize()} failed: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        suffix = " Rerun the same command to resume." if args.command == "audit" else ""
        print(f"{args.command.capitalize()} interrupted.{suffix}", file=sys.stderr)
        return 130
    print(f"WAV files: {summary.total} | Passed: {summary.ok} | "
          f"Issues: {summary.total - summary.ok} | Exact duplicates: {summary.exact_duplicates} | "
          f"Cached: {summary.cached}")
    print(f"Manifest: {args.manifest.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
