"""Build an offline frequency comparison from the local clip review batches."""

import base64
from collections import Counter
import json
import os
from pathlib import Path
from urllib.parse import quote

import numpy as np
import soundfile as sf

from budgie_ai.preprocessing.train import load_review


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data" / "analysis" / "clip-patterns.html"
BATCHES = {
    "review-batch-01": "reviewed",
    "background-review-02": "reviewed",
    "sample-review-03": "unreviewed",
    "sample-review-04-1000": "default",
}
FREQUENCY_EDGES = np.arange(1000, 8001, 125)
HALF_WINDOW_STEPS = 30
MIN_CONTRAST_DB = 8
SWEEP_SEEDS = ("clip-027", "clip-037")
PATTERN_NAMES = {
    "seed-sweep": "Seed-like downward sweep",
    "steady": "Steady band",
    "falling": "Other falling contour",
    "rising": "Rising contour",
    "variable": "Variable contour",
    "unclear": "Outside band or unclear",
    "low-contrast": "Low contrast",
}


def frequency_window(path):
    samples, rate = sf.read(path, dtype="float32", always_2d=True)
    frame, hop = round(rate * 0.020), round(rate * 0.005)
    if rate <= 16000 or len(samples) < frame or not np.isfinite(samples).all():
        raise ValueError(f"Cannot measure 1–8 kHz in {path}")
    frames = np.lib.stride_tricks.sliding_window_view(samples, frame, axis=0)[::hop]
    window = np.hanning(frame).astype(np.float32)
    spectrum = np.fft.rfft(frames * window, axis=-1)
    power = np.square(np.abs(spectrum)).mean(axis=1)
    bins = np.searchsorted(np.fft.rfftfreq(frame, 1 / rate), FREQUENCY_EDGES)
    bands = np.diff(np.cumsum(np.pad(power, ((0, 0), (1, 0))), dtype=np.float64, axis=1)[:, bins])
    totals = bands.sum(axis=1)
    peak = int(totals.argmax())
    contrast = 10 * np.log10(max(totals[peak], 1e-12) / max(np.median(totals), 1e-12))

    # Leave the portion outside the clip blank. Align to the loudest frame without time stretching.
    low = max(0, peak - HALF_WINDOW_STEPS)
    high = min(len(bands), peak + HALF_WINDOW_STEPS + 1)
    start = low - peak + HALF_WINDOW_STEPS
    stop = start + high - low
    patch = bands[low:high]
    grid = np.zeros((2 * HALF_WINDOW_STEPS + 1, bands.shape[1]), dtype=np.uint8)
    relative = 10 * np.log10(np.maximum(patch, 1e-12) / max(patch.max(), 1e-12))
    grid[start:stop] = np.rint(np.clip((relative + 35) / 35, 0, 1) * 255)
    strongest_band = int(bands[peak].argmax())
    center_khz = (FREQUENCY_EDGES[strongest_band] + 62.5) / 1000
    return grid, (peak * hop + frame / 2) / rate, contrast, center_khz, [start, stop]


def collect_clips():
    sources = {}
    seen_pcm = set()
    inventory = Counter()
    clips = []
    for batch, review_status in BATCHES.items():
        folder = ROOT / "data" / "processed" / batch
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8-sig"))
        labels = load_review((folder / "review.txt").read_text(encoding="utf-8-sig"))
        explicit = folder / "explicit-labels.txt"
        overrides = load_review(explicit.read_text(encoding="utf-8-sig")) if explicit.exists() else {}
        for row in manifest:
            inventory["clips"] += 1
            if row["pcm_sha256"] in seen_pcm:
                inventory["duplicates"] += 1
                continue
            seen_pcm.add(row["pcm_sha256"])
            clip_id = row["clip_id"]
            label = labels.get(clip_id)
            status = "reviewed" if clip_id in overrides else review_status
            if label is None or not label.label:
                status = "unreviewed"
            path = folder / row["file"]
            grid, center, contrast, frequency, valid = frequency_window(path)
            source_id = row["recording_id"]
            source = sources.setdefault(source_id, len(sources) + 1)
            offset = row.get("source_start_seconds", row["start_frame"] / row["sample_rate"])
            clips.append({
                "id": clip_id, "batch": batch, "source": source, "status": status,
                "label": label.label if label else "", "offset": round(offset, 3),
                "center": round(center, 3), "contrast": round(contrast, 1),
                "frequency": round(frequency, 3), "valid": valid,
                "candidate": bool(contrast >= MIN_CONTRAST_DB),
                "audio": quote(Path(os.path.relpath(path, OUTPUT.parent)).as_posix()),
                "grid": base64.b64encode(grid).decode("ascii"),
            })
    inventory["sources"] = len(sources)
    return clips, inventory


def group_patterns(clips):
    grids = np.stack([
        np.frombuffer(base64.b64decode(clip["grid"]), dtype=np.uint8)
        .reshape(2 * HALF_WINDOW_STEPS + 1, -1)
        for clip in clips
    ])
    frequencies = (FREQUENCY_EDGES[:-1] + FREQUENCY_EDGES[1:]) / 2000
    contour_band = (frequencies >= 2) & (frequencies <= 4.5)
    contour_grid = grids[:, :, contour_band]
    ridge = frequencies[contour_band][contour_grid.argmax(axis=2)]
    strength = contour_grid.max(axis=2)

    # Compare the strongest band just before the peak and shortly after it.
    early = slice(HALF_WINDOW_STEPS - 5, HALF_WINDOW_STEPS + 1)
    late = slice(HALF_WINDOW_STEPS + 2, HALF_WINDOW_STEPS + 8)
    early_khz = np.median(ridge[:, early], axis=1)
    late_khz = np.median(ridge[:, late], axis=1)
    change = late_khz - early_khz
    low, high = np.quantile(ridge[:, early.start:late.stop], [0.1, 0.9], axis=1)
    # A display value of 170 is about 12 dB below the window's strongest bin.
    strong = ((strength[:, early] >= 170).sum(axis=1) >= 4) & (
        (strength[:, late] >= 170).sum(axis=1) >= 4
    )
    candidate = np.array([clip["candidate"] for clip in clips])
    in_band = np.array([2 <= clip["frequency"] <= 4.5 for clip in clips])
    clear = candidate & in_band & strong
    falling = clear & (change <= -0.30)

    indices = {(clip["batch"], clip["id"]): index for index, clip in enumerate(clips)}
    seeds = [indices["review-batch-01", clip_id] for clip_id in SWEEP_SEEDS]
    # Compare −40 to +85 ms with extra weight on prominent parts of the shape.
    features = grids[:, HALF_WINDOW_STEPS - 8:HALF_WINDOW_STEPS + 18].astype(np.float32)
    features = np.square(features.reshape(len(clips), -1))
    features /= np.maximum(np.linalg.norm(features, axis=1, keepdims=True), 1)
    seed_scores = (features @ features[seeds].T).max(axis=1).clip(0, 1)
    seed_like = falling & (early_khz >= 3) & (early_khz <= 4) & (late_khz <= 3.1875) & (seed_scores >= 0.62)

    patterns = np.select(
        [seed_like, falling, clear & (change >= 0.30), clear & (high - low <= 0.375), clear, candidate],
        ["seed-sweep", "falling", "rising", "steady", "variable", "unclear"],
        default="low-contrast",
    )
    for index, clip in enumerate(clips):
        clip["pattern"] = str(patterns[index])
        if clear[index]:
            clip["contour"] = [round(float(early_khz[index]), 3), round(float(late_khz[index]), 3)]
        if seed_like[index]:
            clip["seed_score"] = round(float(seed_scores[index]), 4)
            clip["seed"] = index in seeds


def main():
    clips, inventory = collect_clips()
    group_patterns(clips)
    data = json.dumps({"clips": clips, "inventory": inventory, "patterns": PATTERN_NAMES}, separators=(",", ":"))
    template = Path(__file__).with_name("clip_patterns.html").read_text(encoding="utf-8")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(template.replace("__CLIP_DATA__", data.replace("<", "\\u003c")), encoding="utf-8")
    print(f"Scanned {inventory['clips']} clips. {inventory['duplicates']} exact audio duplicates skipped.")
    print(Counter(clip["pattern"] for clip in clips))
    print(OUTPUT)


if __name__ == "__main__":
    main()
