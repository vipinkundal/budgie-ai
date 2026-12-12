"""Build an offline frequency comparison from the local clip review batches."""

import base64
from collections import Counter
import csv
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
MIN_RIDGE_POWER_SHARE = 0.30
SWEEP_SEEDS = ("clip-027", "clip-037")
MOTIFS = {
    "steady-33": ("steady", (("review-batch-01", "clip-015"), ("review-batch-01", "clip-035"))),
    "short-rise": ("rising", (("review-batch-01", "clip-025"), ("background-review-02", "clip-049"))),
    "high-fall": ("falling", (("review-batch-01", "clip-036"), ("background-review-02", "clip-059"))),
}
MOTIF_SIMILARITY = 0.62
PATTERN_NAMES = {
    "seed-sweep": "Seed-like downward sweep",
    "steady-33": "Steady near 3.3 kHz",
    "short-rise": "Short upward sweep",
    "high-fall": "Higher downward sweep",
    "steady": "Other steady bands",
    "falling": "Other falling contours",
    "rising": "Other rising contours",
    "variable": "Variable contour",
    "review-other": "Other sounds from sweep review",
    "broadband": "Broadband or overlapping sound",
    "unclear": "Outside band or unclear",
    "low-contrast": "Low contrast",
}


def frequency_window(path, center_seconds=None):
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
    if center_seconds is None:
        peak = int(totals.argmax())
    else:
        peak = round((center_seconds * rate - frame / 2) / hop)
        if not 0 <= peak < len(totals):
            raise ValueError(f"Reviewed sound time outside the clip: {path}")
    contrast = 10 * np.log10(max(totals[peak], 1e-12) / max(np.median(totals), 1e-12))

    # Leave the portion outside the clip blank and keep the original time scale.
    low = max(0, peak - HALF_WINDOW_STEPS)
    high = min(len(bands), peak + HALF_WINDOW_STEPS + 1)
    start = low - peak + HALF_WINDOW_STEPS
    stop = start + high - low
    patch = bands[low:high]
    grid = np.zeros((2 * HALF_WINDOW_STEPS + 1, bands.shape[1]), dtype=np.uint8)
    relative = 10 * np.log10(np.maximum(patch, 1e-12) / max(patch.max(), 1e-12))
    grid[start:stop] = np.rint(np.clip((relative + 35) / 35, 0, 1) * 255)
    # The overview pools the same spectrum frames into 10 ms columns across the clip.
    overview_hop = round(rate * 0.010)
    overview_steps = (len(samples) + overview_hop - 1) // overview_hop
    overview = np.zeros((overview_steps, bands.shape[1]))
    overview_columns = (np.arange(len(bands)) * hop + frame // 2) // overview_hop
    np.maximum.at(overview, overview_columns, bands)
    overview_db = 10 * np.log10(np.maximum(overview, 1e-12) / max(overview.max(), 1e-12))
    overview_grid = np.rint(np.clip((overview_db + 35) / 35, 0, 1) * 255).astype(np.uint8)
    strongest_band = int(bands[peak].argmax())
    return {
        "grid": base64.b64encode(grid).decode("ascii"),
        "overview_grid": base64.b64encode(overview_grid).decode("ascii"),
        "overview_steps": overview_steps,
        "duration": len(samples) / rate,
        "half_span": (HALF_WINDOW_STEPS + 0.5) * hop / rate,
        "center": round((peak * hop + frame / 2) / rate, 6),
        "contrast": round(contrast, 1),
        "frequency": round((FREQUENCY_EDGES[strongest_band] + 62.5) / 1000, 3),
        "valid": [start, stop],
        "candidate": bool(contrast >= MIN_CONTRAST_DB),
    }


def collect_clips(pattern_reviews):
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
            pattern_review = pattern_reviews.get((batch, clip_id))
            center_seconds = float(pattern_review["center_seconds"]) if pattern_review else None
            sound = frequency_window(path, center_seconds)
            source_id = row["recording_id"]
            source = sources.setdefault(source_id, len(sources) + 1)
            offset = row.get("source_start_seconds", row["start_frame"] / row["sample_rate"])
            clip = {
                "id": clip_id, "batch": batch, "source": source, "status": status,
                "label": label.label if label else "", "offset": round(offset, 3),
                **sound,
                "video_note": (
                    "The source shot shows Australian king parrots. The caller is unverified."
                    if (batch, clip_id) == ("review-batch-01", "clip-025") else None
                ),
                "audio": quote(Path(os.path.relpath(path, OUTPUT.parent)).as_posix()),
            }
            if pattern_review:
                clip["pattern_review"] = {"pattern": pattern_review["pattern"], "reason": pattern_review["reason"]}
            clips.append(clip)
    inventory["sources"] = len(sources)
    return clips, inventory


def group_patterns(clips, sweep_reviews):
    grids = np.stack([
        np.frombuffer(base64.b64decode(clip["grid"]), dtype=np.uint8)
        .reshape(2 * HALF_WINDOW_STEPS + 1, -1)
        for clip in clips
    ])
    frequencies = (FREQUENCY_EDGES[:-1] + FREQUENCY_EDGES[1:]) / 2000
    contour_band = (frequencies >= 2) & (frequencies <= 4.5)
    contour_indices = np.flatnonzero(contour_band)
    contour_grid = grids[:, :, contour_indices]
    ridge_indices = contour_indices[contour_grid.argmax(axis=2)]
    ridge = frequencies[ridge_indices]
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
    verdicts = np.array([
        sweep_reviews.get((clip["batch"], clip["id"]), {}).get("verdict", "") for clip in clips
    ])
    # A shifting peak inside a broad burst is insufficient evidence of a pitch contour.
    relative_power = np.where(grids > 0, 10 ** ((grids.astype(np.float32) / 255 - 1) * 3.5), 0)
    near_ridge = np.abs(np.arange(len(frequencies)) - ridge_indices[..., None]) <= 1
    ridge_share = (relative_power * near_ridge).sum(axis=2) / np.maximum(relative_power.sum(axis=2), 1e-12)
    concentrated = np.minimum(np.median(ridge_share[:, early], axis=1),
                              np.median(ridge_share[:, late], axis=1)) >= MIN_RIDGE_POWER_SHARE
    broadband = candidate & in_band & strong & ~concentrated & (verdicts != "match")
    clear = candidate & in_band & strong & (concentrated | (verdicts == "match"))
    falling = clear & (change <= -0.30)

    indices = {(clip["batch"], clip["id"]): index for index, clip in enumerate(clips)}
    seeds = [indices["review-batch-01", clip_id] for clip_id in SWEEP_SEEDS]
    # Compare −40 to +85 ms with extra weight on prominent parts of the shape.
    features = grids[:, HALF_WINDOW_STEPS - 8:HALF_WINDOW_STEPS + 18].astype(np.float32)
    features = np.square(features.reshape(len(clips), -1))
    features /= np.maximum(np.linalg.norm(features, axis=1, keepdims=True), 1)
    seed_scores = (features @ features[seeds].T).max(axis=1).clip(0, 1)
    seed_like = falling & (early_khz >= 3) & (early_khz <= 4) & (late_khz <= 3.1875) & (seed_scores >= 0.62)
    seed_like &= ~np.isin(verdicts, ["different", "unclear"])

    patterns = np.select(
        [verdicts == "different", verdicts == "unclear", broadband, seed_like, falling,
         clear & (change >= 0.30), clear & (high - low <= 0.375), clear, candidate],
        ["review-other", "unclear", "broadband", "seed-sweep", "falling", "rising", "steady", "variable", "unclear"],
        default="low-contrast",
    )
    # A clip must share the contour family and resemble both reviewed references.
    # Each reference pair comes from two different source recordings.
    for motif, (family, reference_ids) in MOTIFS.items():
        references = [indices[reference_id] for reference_id in reference_ids]
        scores = (features @ features[references].T).min(axis=1).clip(0, 1)
        for index in np.flatnonzero((patterns == family) & (scores >= MOTIF_SIMILARITY)):
            patterns[index] = motif
            clips[index]["motif_score"] = round(float(scores[index]), 4)
            clips[index]["motif_reference"] = index in references

    for index, clip in enumerate(clips):
        clip["pattern"] = clip.get("pattern_review", {}).get("pattern", str(patterns[index]))
        review = sweep_reviews.get((clip["batch"], clip["id"]))
        if review:
            clip["sweep_review"] = {"verdict": review["verdict"], "reason": review["reason"]}
        if clear[index]:
            clip["contour"] = [round(float(early_khz[index]), 3), round(float(late_khz[index]), 3)]
        if seed_like[index]:
            clip["seed_score"] = round(float(seed_scores[index]), 4)
            clip["seed"] = index in seeds


def main():
    with (ROOT / "configs" / "downward-sweep-review.csv").open(encoding="utf-8", newline="") as handle:
        sweep_reviews = {(row["batch"], row["clip_id"]): row for row in csv.DictReader(handle)}
    pattern_reviews = {}
    for filename in (
        "unclear-pattern-review.csv",
        "rising-contour-review.csv",
        "falling-contour-review.csv",
        "unclear-pattern-follow-up.csv",
    ):
        with (ROOT / "configs" / filename).open(encoding="utf-8", newline="") as handle:
            pattern_reviews.update({(row["batch"], row["clip_id"]): row for row in csv.DictReader(handle)})
    clips, inventory = collect_clips(pattern_reviews)
    group_patterns(clips, sweep_reviews)
    data = json.dumps({"clips": clips, "inventory": inventory, "patterns": PATTERN_NAMES}, separators=(",", ":"))
    template = Path(__file__).with_name("clip_patterns.html").read_text(encoding="utf-8")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(template.replace("__CLIP_DATA__", data.replace("<", "\\u003c")), encoding="utf-8")
    print(f"Scanned {inventory['clips']} clips. {inventory['duplicates']} exact audio duplicates skipped.")
    print(Counter(clip["pattern"] for clip in clips))
    print(OUTPUT)


if __name__ == "__main__":
    main()
