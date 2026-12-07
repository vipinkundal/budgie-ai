"""Find candidate vocal events using energy and spectral flux."""

import hashlib
import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf

from ..audit import file_signature

VERSION = "spectral-baseline-1"
SETTINGS = {
    "frame_ms": 20, "hop_ms": 5, "adaptive_seconds": 5,
    "min_event_ms": 30, "max_event_ms": 5000, "merge_gap_ms": 100, "padding_ms": 150,
    "band_low_hz": 1000, "band_high_hz": 10000, "energy_floor_dbfs": -55,
    "energy_margin_db": 10, "flux_margin_db": 12,
}


def active_windows(audio: sf.SoundFile, frame: int, hop: int) -> Iterator[tuple[int, int]]:
    rate = audio.samplerate
    batch_size = round(SETTINGS["adaptive_seconds"] * rate / hop)
    fft_size = 1 << (frame - 1).bit_length()
    hz = np.fft.rfftfreq(fft_size, d=1 / rate)
    band = (hz >= SETTINGS["band_low_hz"]) & (hz <= SETTINGS["band_high_hz"])
    if not band.any():
        raise ValueError("Source sample rate does not cover the detector's frequency band")
    window = np.hanning(frame).astype(np.float32)
    scale = np.sqrt(2 / (fft_size * np.square(window).sum()))
    previous = np.zeros((audio.channels, np.count_nonzero(band)), dtype=np.float32)
    for start in range(0, audio.frames, batch_size * hop):
        count = min(batch_size, (audio.frames - start + hop - 1) // hop)
        required = (count - 1) * hop + frame
        audio.seek(start)
        samples = audio.read(required, dtype="float32", always_2d=True)
        if len(samples) != min(required, audio.frames - start):
            raise ValueError("Audio ended before the expected frame count")
        samples = np.pad(samples, ((0, required - len(samples)), (0, 0)))
        frames = np.lib.stride_tricks.sliding_window_view(samples, frame, axis=0)[::hop]
        spectrum = np.abs(np.fft.rfft(frames * window, n=fft_size)[..., band]) * scale
        magnitude = np.linalg.norm(spectrum, axis=-1).max(axis=1)
        changes = np.diff(spectrum, axis=0, prepend=previous[None, :, :])
        flux = np.linalg.norm(np.maximum(changes, 0), axis=-1).max(axis=1)
        previous = spectrum[-1]
        energy_db = 20 * np.log10(np.maximum(magnitude, 1e-8))
        flux_db = 20 * np.log10(np.maximum(flux, 1e-8))
        floor = max(SETTINGS["energy_floor_dbfs"], float(np.median(energy_db)))
        active = (energy_db >= floor + SETTINGS["energy_margin_db"]) | (
            (energy_db >= floor) & (flux_db >= np.median(flux_db) + SETTINGS["flux_margin_db"])
        )
        for index in np.flatnonzero(active):
            left = start + int(index) * hop
            yield left, min(audio.frames, left + frame)


def candidate_intervals(audio: sf.SoundFile) -> Iterator[tuple[int, int]]:
    rate = audio.samplerate
    frame, hop, minimum, maximum, gap = (
        round(rate * SETTINGS[key] / 1000)
        for key in ("frame_ms", "hop_ms", "min_event_ms", "max_event_ms", "merge_gap_ms")
    )
    if hop <= 0:
        raise ValueError("Source sample rate is too low for the detector")
    first = end = None
    for left, right in active_windows(audio, frame, hop):
        if first is not None and (left > end + gap or right - first > maximum):
            # Limit long sequences to disjoint review windows.
            tail = min(end, left)
            if tail - first >= minimum:
                yield first, tail
            first = None
        first = left if first is None else first
        end = right
    if first is not None and end - first >= minimum:
        yield first, end


def detect_file(source: Path, manifest: Path, output: Path) -> int:
    source = source.resolve(strict=True)
    output = output.resolve()
    if output.suffix.lower() != ".jsonl" or output.is_relative_to(source.parent):
        raise ValueError("Put the .jsonl detection output outside the source directory")
    signature = file_signature(source.stat())
    recording_id = None
    with closing(sqlite3.connect(manifest.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        # Directory audits may have stored the file relative to an ancestor root.
        for parent in source.parents:
            row = db.execute(
                "SELECT recording_id, file_size_bytes, mtime_ns, ctime_ns, device_id, file_identity "
                "FROM recordings WHERE input_root = ? AND source_path = ? AND status = 'ok'",
                (os.path.normcase(str(parent)), source.relative_to(parent).as_posix()),
            ).fetchone()
            if row is not None and row[1:] == signature:
                recording_id = row[0]
                break
    if recording_id is None:
        raise ValueError("Run the WAV audit on this source before detection")
    output.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with TemporaryDirectory(dir=output.parent, prefix=".budgie-detect-") as temporary:
        staged = Path(temporary) / output.name
        with source.open("rb") as stream, sf.SoundFile(stream, mode="r") as audio, staged.open(
            "w", encoding="utf-8", newline="\n"
        ) as events:
            opened = file_signature(os.fstat(stream.fileno()))
            if opened[:2] != signature[:2] or opened[3:] != signature[3:]:
                raise ValueError("Source changed before detection")
            rate = audio.samplerate
            metadata = {"type": "recording", "recording_id": recording_id, "source_path": str(source),
                        "sample_rate": rate, "frame_count": audio.frames, "detector_version": VERSION,
                        "settings": SETTINGS}
            events.write(json.dumps(metadata) + "\n")
            padding = round(rate * SETTINGS["padding_ms"] / 1000)
            for start, end in candidate_intervals(audio):
                event_id = hashlib.sha256(f"{VERSION}:{recording_id}:{start}:{end}".encode()).hexdigest()
                event = {"type": "candidate", "event_id": event_id, "recording_id": recording_id,
                         "start_frame": start, "end_frame": end, "start_seconds": start / rate,
                         "end_seconds": end / rate, "context_start_frame": max(0, start - padding),
                         "context_end_frame": min(audio.frames, end + padding), "review_status": "pending"}
                events.write(json.dumps(event) + "\n")
                count += 1
            if file_signature(os.fstat(stream.fileno())) != opened or file_signature(source.stat()) != signature:
                raise ValueError("Source changed during detection")
        staged.replace(output)
    return count
