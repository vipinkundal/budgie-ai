"""BudgieAI command-line entry point."""

import argparse
import sqlite3
import sys
import tomllib
from pathlib import Path

from filelock import Timeout
from soundfile import LibsndfileError

from .audit import AuditSettings, Recording
from .accounts import Accounts
from .contributions import DEFAULT_INBOX, ReviewQueue, serve_uploads
from .preprocessing.contributed import prepare_contribution_review
from .preprocessing.detect import detect_file
from .preprocessing.sample import sample_batch
from .preprocessing.train import find_call_windows, train_review_batches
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
    train.add_argument("--assumed-budgie-review", type=Path, action="append", default=[],
                       help="A --review file whose budgie labels are assumed; downweight them and exclude from evaluation")
    listen = commands.add_parser("listen", help="Find possible budgie calls in a local audio recording")
    listen.add_argument("--input", required=True, type=Path, help="Audio file to analyze")
    listen.add_argument("--model", required=True, type=Path, help="Trained BudgieAI JSON model")
    serve = commands.add_parser("serve-uploads", help="Receive Android contributions through an HTTPS proxy")
    serve.add_argument("--inbox", type=Path, default=DEFAULT_INBOX)
    serve.add_argument("--port", type=int, default=8765, help="Internal HTTP port")
    serve.add_argument("--bind", default="127.0.0.1", help="Internal listener address (defaults to loopback)")
    serve.add_argument("--pending", type=Path, help="Private temporary review directory")
    serve.add_argument("--apk", type=Path, help="APK to offer at /download/budgie-ai.apk")
    serve.add_argument("--trust-proxy", action="store_true", help="Trust the client IP header set by the private proxy")
    decision = commands.add_parser("decide-contribution", help="Approve or reject a pending clip after watching it")
    decision.add_argument("--inbox", type=Path, default=DEFAULT_INBOX)
    decision.add_argument("--pending", type=Path)
    decision.add_argument("--id", required=True)
    decision.add_argument("decision", choices=["approve", "reject"])
    review = commands.add_parser("review-contributions", help="Trim selected Android contributions for review")
    review.add_argument("--inbox", type=Path, default=DEFAULT_INBOX)
    review.add_argument("--selections", required=True, type=Path, help="CSV of contribution IDs and time ranges")
    review.add_argument("--output", required=True, type=Path, help="New directory for the review batch")
    args = parser.parse_args(argv)

    try:
        if args.command == "serve-uploads":
            serve_uploads(args.inbox, args.port, args.bind, args.pending, args.apk, args.trust_proxy)
            return 0
        if args.command == "decide-contribution":
            accounts = Accounts(args.inbox / "accounts.sqlite", None)
            queue = ReviewQueue(args.inbox, args.pending or args.inbox / ".pending", accounts)
            queue.decide(args.id, args.decision == "approve")
            print(f"Review recorded for {args.id}")
            return 0
        if args.command == "review-contributions":
            count, duplicates = prepare_contribution_review(args.inbox, args.selections, args.output)
            print(f"Review clips: {count} | Exact duplicate clips skipped: {duplicates} | Output: {args.output.resolve()}")
            return 0
        if args.command == "listen":
            count = 0
            for start, end in find_call_windows(args.input, args.model):
                print(f"{start:.2f}-{end:.2f} s | Possible budgie call")
                count += 1
            if not count:
                print("No likely budgie calls detected.")
            return 0
        if args.command == "train":
            model = train_review_batches(args.review, args.output, args.assumed_budgie_review)
            hardware = model["training_device"]
            print(f"Training device: {hardware['device']} ({hardware['name']})")
            print(f"Training counts: {model['training_counts']}")
            print(f"Source-recording evaluation: {model['evaluation']}")
            if "reviewed_only_evaluation" in model:
                print(f"Reviewed-only comparison: {model['reviewed_only_evaluation']}")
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
    except (OSError, sqlite3.Error, LibsndfileError, ValueError, TypeError, RuntimeError, Timeout) as error:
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
