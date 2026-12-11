"""Turn reviewer-selected recording intervals into a standard training review batch."""

import csv
import hashlib
import json
import math
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ..audit import AuditSettings
from ..contributions import CONSENT_VERSION, MAX_DURATION, MOV_INPUT, contribution_id
from ..storage import run_audit
from .sample import CLIP_SECONDS, sample_batch


def read_selections(path: Path) -> dict[str, list[dict]]:
    selections = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        required = {"contribution_id", "start_seconds", "end_seconds", "observed_behavior"}
        if not required <= set(rows.fieldnames or []):
            raise ValueError(f"Selection CSV columns required: {', '.join(sorted(required))}")
        for row in rows:
            try:
                identifier = contribution_id(row["contribution_id"].strip())
                start, end = float(row["start_seconds"]), float(row["end_seconds"])
                if not math.isfinite(end) or not 0 <= start < end <= MAX_DURATION:
                    raise ValueError("Use finite start and end times within the recording")
                if end - start > CLIP_SECONDS + 1e-9:
                    raise ValueError(f"Select at most {CLIP_SECONDS} seconds per clip")
                behavior = row["observed_behavior"].strip()
            except (AttributeError, TypeError, ValueError) as error:
                raise ValueError(f"Selection CSV line {rows.line_num}: {error}") from error
            selections.setdefault(identifier, []).append({
                "start_seconds": start, "end_seconds": end, "observed_behavior": behavior,
            })
    if not selections:
        raise ValueError("Select at least one interval to review")
    return selections


def prepare_contribution_review(inbox: Path, selections: Path, output: Path) -> tuple[int, int]:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise ValueError("Install FFmpeg with ffmpeg on PATH")
    output = output.resolve()
    inbox = inbox.resolve(strict=True)
    if output.is_relative_to(inbox) or output.exists():
        raise ValueError("Choose a new review directory outside the contribution inbox")
    windows = read_selections(selections)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".contribution-review-", dir=output.parent) as directory:
        temporary = Path(directory)
        wavs = temporary / "wavs"
        wavs.mkdir()
        recordings = {}
        for identifier, selection in windows.items():
            folder = inbox / identifier
            receipt = json.loads((folder / "receipt.json").read_text(encoding="utf-8"))
            original = folder / "original.mp4"
            with original.open("rb") as stream:
                sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
            if (receipt.get("contribution_id"), receipt.get("consent_version"), receipt.get("sha256")) != (
                identifier, CONSENT_VERSION, sha256,
            ):
                raise ValueError(f"Original or training consent does not match the receipt for {identifier}")
            wav = wavs / f"{identifier}.wav"
            try:
                subprocess.run(
                    [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-copyts", "-start_at_zero",
                     *MOV_INPUT, "-i", str(original), "-map", "0:a:0", "-vn", "-map_metadata", "-1",
                     "-af", "aresample=async=1:first_pts=0", "-t", str(MAX_DURATION),
                     "-c:a", "pcm_s16le", str(wav)],
                    capture_output=True, check=True, timeout=30,
                )
            except subprocess.SubprocessError as error:
                raise ValueError(f"Could not extract audio from contribution {identifier}") from error
            with wav.open("rb") as stream:
                audio_id = hashlib.file_digest(stream, "sha256").hexdigest()
            if audio_id in recordings:
                raise ValueError(f"Select just one contribution for identical extracted audio: {identifier}")
            recordings[audio_id] = {"recording_id": audio_id, "windows": selection}
        manifest = temporary / "audit.sqlite"
        audit = run_audit(wavs, manifest, AuditSettings())
        if audit.ok != len(recordings):
            raise ValueError("Some selected contributions did not pass the audio audit")
        index = temporary / "index.json"
        index.write_text(json.dumps({"audit_manifest": str(manifest), "recordings": list(recordings.values())}),
                         encoding="utf-8")
        return sample_batch(index, output)
