"""BudgieAI command-line entry point."""

import argparse
import sqlite3
import sys
import tomllib
from pathlib import Path

from filelock import Timeout

from .audit import AuditSettings, Recording
from .storage import run_audit


def print_progress(recording: Recording, cached: bool) -> None:
    status = "cached" if cached else recording.status
    detail = f" ({recording.error})" if recording.error else ""
    print(f"[{status}] {recording.source_path}{detail}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="budgie-ai")
    commands = parser.add_subparsers(dest="command", required=True)
    audit = commands.add_parser("audit", help="Inventory WAVs and write a SQLite manifest")
    audit.add_argument("--input", required=True, type=Path, help="Directory of original WAVs")
    audit.add_argument("--manifest", type=Path, default=Path("data/manifests/audit.sqlite"))
    audit.add_argument("--config", type=Path, help="TOML audit settings")
    audit.add_argument("--force", action="store_true", help="Rehash and decode all inputs")
    audit.add_argument("--quiet", action="store_true", help="Print only the final summary")
    args = parser.parse_args(argv)

    try:
        if args.config:
            with args.config.open("rb") as stream:
                settings = AuditSettings(**tomllib.load(stream).get("audit", {}))
        else:
            settings = AuditSettings()
        summary = run_audit(args.input, args.manifest, settings, force=args.force,
                            progress=None if args.quiet else print_progress)
    except (OSError, sqlite3.Error, ValueError, TypeError, Timeout) as error:
        print(f"Audit failed: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Audit interrupted. Rerun the same command to resume.", file=sys.stderr)
        return 130
    print(f"WAV files: {summary.total} | Passed: {summary.ok} | "
          f"Issues: {summary.total - summary.ok} | Exact duplicates: {summary.exact_duplicates} | "
          f"Cached: {summary.cached}")
    print(f"Manifest: {args.manifest.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
