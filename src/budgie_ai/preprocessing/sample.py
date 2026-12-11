"""Extract a representative, deduplicated batch for manual listening."""

import hashlib
import json
import random
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import soundfile as sf

from ..audit import file_signature

CLIP_SECONDS = 2


def review_proposals(recording: dict, rate: int, frames: int):
    if "windows" in recording:
        for window in recording["windows"]:
            start = round(window["start_seconds"] * rate)
            end = round(window["end_seconds"] * rate)
            if not 0 <= start < end <= frames or end - start > CLIP_SECONDS * rate:
                raise ValueError(f"Review window is outside the audio or exceeds {CLIP_SECONDS} seconds")
            yield "manual", [(start, end, None, window["observed_behavior"])]
        return

    length = min(CLIP_SECONDS * rate, frames)
    for method, intervals in clip_proposals(recording["events"], frames, length,
                                            random.Random(recording["recording_id"])):
        yield method, ((start, start + length, event, None) for start, event in intervals)


def clip_proposals(events: list[dict], frames: int, length: int, rng: random.Random):
    for quarter in range(4):
        events_in_quarter = [event for event in events
                             if quarter * frames <= 4 * event["start_frame"] < (quarter + 1) * frames]
        rng.shuffle(events_in_quarter)
        yield "candidate", (
            (max(0, min((event["start_frame"] + event["end_frame"] - length) // 2, frames - length)),
             event["event_id"]) for event in events_in_quarter
        )
    for half in range(2):
        first, last = (frames - length) * half // 2, (frames - length) * (half + 1) // 2
        starts = rng.sample(range(first, last + 1), min(64, last - first + 1))
        yield "random", ((start, None) for start in starts)


def sample_batch(index: Path, output: Path) -> tuple[int, int]:
    batch = json.loads(index.read_text(encoding="utf-8"))
    manifest = Path(batch["audit_manifest"]).resolve(strict=True)
    output = output.resolve()
    if output.exists():
        raise ValueError(f"Choose a new review directory: {output}")
    with closing(sqlite3.connect(manifest.as_uri() + "?mode=ro", uri=True)) as db:
        audited = {
            row[0]: row[1:] for row in db.execute(
                "SELECT recording_id, input_root, source_path, file_size_bytes, mtime_ns, "
                "ctime_ns, device_id, file_identity FROM recordings WHERE status = 'ok' AND duplicate_of IS NULL"
            )
        }
    if any(output.is_relative_to(Path(row[0]).resolve()) for row in audited.values()):
        raise ValueError("Put the review batch outside the source archive")
    output.parent.mkdir(parents=True, exist_ok=True)
    clips = []
    fingerprints = set()
    duplicates = 0
    with TemporaryDirectory(dir=output.parent, prefix=".budgie-review-") as temporary:
        staged = Path(temporary) / "review"
        staged.mkdir()
        for recording in batch["recordings"]:
            recording_id = recording["recording_id"]
            if recording_id not in audited:
                raise ValueError(f"The batch references an unavailable audited recording: {recording_id}")
            input_root, source_path, *cached_signature = audited[recording_id]
            root = Path(input_root).resolve(strict=True)
            source = root / source_path
            signature = tuple(cached_signature)
            if file_signature(source.lstat()) != signature:
                raise ValueError(f"Audit the changed source before sampling: {source}")
            metadata = None
            if "windows" not in recording:
                with Path(recording["candidate_file"]).open(encoding="utf-8") as stream:
                    metadata = json.loads(next(stream))
                    if metadata["recording_id"] != recording_id:
                        raise ValueError(f"Candidate timestamps do not match the source: {source}")
                    recording = {**recording, "events": [json.loads(line) for line in stream]}
            used_intervals = []
            attempted_starts = set()
            with source.open("rb") as stream, sf.SoundFile(stream, mode="r") as audio:
                if metadata and (metadata["sample_rate"], metadata["frame_count"]) != (audio.samplerate, audio.frames):
                    raise ValueError(f"Candidate timestamps do not match the audio layout: {source}")
                rate = audio.samplerate
                for method, proposals in review_proposals(recording, rate, audio.frames):
                    for start, end, event_id, behavior in proposals:
                        if any(start < other_end and other_start < end for other_start, other_end in used_intervals):
                            if method == "manual":
                                raise ValueError(f"Selected review windows overlap for {source_path}")
                            continue
                        if (start, end) in attempted_starts:
                            continue
                        length = end - start
                        attempted_starts.add((start, end))
                        audio.seek(start)
                        samples = audio.read(length, dtype="int16", always_2d=True)
                        if len(samples) != length:
                            raise ValueError(f"Could not read the complete clip from {source}")
                        fingerprint = hashlib.sha256(f"{rate}:{audio.channels}:".encode())
                        fingerprint.update(samples.astype("<i2", copy=False).tobytes())
                        digest = fingerprint.hexdigest()
                        if digest in fingerprints:
                            duplicates += 1
                            continue
                        clip_id = f"clip-{len(clips) + 1:03d}"
                        filename = f"{clip_id}.wav"
                        sf.write(staged / filename, samples, rate, subtype="PCM_16")
                        clip = {"clip_id": clip_id, "file": filename, "recording_id": recording_id,
                                "source_path": source_path, "start_frame": start, "end_frame": end,
                                "sample_rate": rate, "selection": method, "event_id": event_id,
                                "pcm_sha256": digest, "label": None}
                        if method == "manual":
                            clip["observed_behavior"] = behavior
                        clips.append(clip)
                        fingerprints.add(digest)
                        used_intervals.append((start, end))
                        break
            if file_signature(source.lstat()) != signature:
                raise ValueError(f"Source changed during sampling: {source}")

        (staged / "manifest.json").write_text(json.dumps(clips, indent=2) + "\n", encoding="utf-8")
        instructions = (
            "Listen to each WAV and mark budgie, background, mixed, or unsure.\n"
            "Use mixed for a budgie call obscured by other audio. Add call start/end seconds within the clip "
            "if you can hear the boundaries.\n"
            "Example: clip-001 | budgie | 0.4–0.7 s\n\n"
        )
        (staged / "review.txt").write_text(
            instructions + "".join(f"{clip['clip_id']} | \n" for clip in clips), encoding="utf-8"
        )
        staged.rename(output)
    return len(clips), duplicates
