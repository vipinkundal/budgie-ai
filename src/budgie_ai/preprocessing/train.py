"""Train and evaluate a first clip-level budgie call classifier."""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf

VERSION = "spectral-logistic-1"
BANDS_HZ = (300, 1000, 2000, 4000, 8000, 12000)
MIN_SCALE = 1e-6


@dataclass(frozen=True)
class ClipLabel:
    label: str
    timing_note: str | None


def load_review(text: str) -> dict[str, ClipLabel]:
    labels = {}
    allowed = {"budgie", "background", "mixed", "unsure", "empty"}
    for line in text.splitlines():
        if not line.startswith("clip-"):
            continue
        clip_id, label, *notes = (field.strip() for field in line.split("|"))
        if label and label not in allowed:
            raise ValueError(f"Unknown label for {clip_id}: {label}")
        if clip_id in labels:
            raise ValueError(f"Repeated review entry: {clip_id}")
        labels[clip_id] = ClipLabel(label, " | ".join(notes) or None)
    return labels


def clip_features(samples: np.ndarray, rate: int) -> np.ndarray:
    """Summarize spectral shape and dynamics across a clip's channels."""
    frame, hop = round(0.020 * rate), round(0.010 * rate)
    if len(samples) == 0 or frame < 2 or hop < 1 or not np.isfinite(samples).all():
        raise ValueError("Invalid audio for feature extraction")
    samples = np.pad(samples, ((0, max(0, frame - len(samples))), (0, 0)))
    frames = np.lib.stride_tricks.sliding_window_view(samples, frame, axis=0)[::hop]
    hz = np.fft.rfftfreq(frame, d=1 / rate)
    power = np.square(np.abs(np.fft.rfft(frames * np.hanning(frame)))).mean(axis=1)
    total = power.sum(axis=1)
    bands = np.column_stack([power[:, (hz >= low) & (hz < high)].sum(axis=1)
                             for low, high in zip(BANDS_HZ, BANDS_HZ[1:])])
    relative = bands / np.maximum(total[:, None], 1e-12)
    energy = 10 * np.log10(np.maximum(total / frame ** 2, 1e-12))
    energy_spread = np.percentile(energy, 90) - np.percentile(energy, 10)
    return np.r_[np.percentile(relative, (50, 90), axis=0).ravel(), energy_spread]


def sigmoid(scores: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-np.clip(scores, -60, 60)))


def fit(features: np.ndarray, labels: np.ndarray) -> dict:
    """Fit class-balanced L2 logistic regression from zero-initialized weights."""
    counts = np.bincount(labels, minlength=2)
    if not counts.all():
        raise ValueError("Training requires both budgie and background labels")
    mean = features.mean(axis=0)
    scale = np.maximum(features.std(axis=0), MIN_SCALE)
    transformed = (features - mean) / scale
    # The intercept has its own column and is left unregularized.
    design = np.column_stack((transformed, np.ones(len(features))))
    weight = len(labels) / (2 * counts[labels])
    coefficients = np.zeros(design.shape[1])
    for _ in range(600):
        residual = weight * (sigmoid(design @ coefficients) - labels)
        gradient = design.T @ residual / len(labels)
        gradient[:-1] += 0.05 * coefficients[:-1]
        coefficients -= 0.05 * gradient
    return {"mean": mean.tolist(), "scale": scale.tolist(),
            "weights": coefficients[:-1].tolist(), "intercept": float(coefficients[-1])}


def score(features: np.ndarray, parameters: dict) -> np.ndarray:
    transformed = (features - parameters["mean"]) / parameters["scale"]
    return sigmoid(transformed @ parameters["weights"] + parameters["intercept"])


def evaluate(features: np.ndarray, labels: np.ndarray, groups: np.ndarray) -> dict:
    predictions = []
    skipped = []
    for group in sorted(set(groups)):
        test = groups == group
        train = ~test
        if len(set(labels[train])) < 2:
            skipped.append(str(group))
            continue
        scores = score(features[test], fit(features[train], labels[train]))
        predictions.extend(zip(labels[test].tolist(), (scores >= 0.5).astype(int).tolist()))
    positives = sum(actual == 1 for actual, _ in predictions)
    negatives = len(predictions) - positives
    true_positive = predictions.count((1, 1))
    true_negative = predictions.count((0, 0))
    sensitivity = true_positive / positives if positives else None
    specificity = true_negative / negatives if negatives else None
    balanced = (sensitivity + specificity) / 2 if positives and negatives else None
    return {"method": "leave-one-source-recording-out", "evaluated_clips": len(predictions),
            "skipped_recording_ids": skipped, "true_positive": true_positive,
            "false_positive": negatives - true_negative, "true_negative": true_negative,
            "false_negative": positives - true_positive, "sensitivity": sensitivity,
            "specificity": specificity, "balanced_accuracy": balanced}


def train_review_batches(reviews: Sequence[Path], output: Path) -> dict:
    reviews = [review.resolve(strict=True) for review in reviews]
    output = output.resolve()
    if (output.suffix.lower() != ".json" or output.exists()
            or any(output.is_relative_to(review.parent) for review in reviews)):
        raise ValueError("Choose a new .json model path outside the review batches")
    features, targets, sources, annotations = [], [], [], []
    fingerprints = set()
    review_batches = []
    for batch_number, review in enumerate(reviews, start=1):
        review_bytes = review.read_bytes()
        labels = load_review(review_bytes.decode("utf-8-sig"))
        manifest_bytes = (review.parent / "manifest.json").read_bytes()
        clips = json.loads(manifest_bytes)
        unknown = labels.keys() - {clip["clip_id"] for clip in clips}
        if unknown:
            raise ValueError(f"Review includes unknown clips: {', '.join(sorted(unknown))}")
        review_batches.append({"batch": batch_number, "review_sha256": hashlib.sha256(review_bytes).hexdigest(),
                               "clip_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest()})
        for clip in clips:
            label = labels.get(clip["clip_id"], ClipLabel("", None))
            annotations.append({"batch": batch_number, "clip_id": clip["clip_id"], "label": label.label,
                                "timing_note": label.timing_note, "recording_id": clip["recording_id"]})
            if label.label not in {"budgie", "background"}:
                continue
            pcm, rate = sf.read(review.parent / clip["file"], dtype="int16", always_2d=True)
            digest = hashlib.sha256(f"{rate}:{pcm.shape[1]}:".encode())
            digest.update(pcm.astype("<i2", copy=False).tobytes())
            fingerprint = digest.hexdigest()
            if fingerprint != clip["pcm_sha256"]:
                raise ValueError(f"Review clip audio differs from the manifest: {clip['file']}")
            if fingerprint in fingerprints:
                raise ValueError(f"Duplicate audio across reviewed clips: {clip['file']}")
            fingerprints.add(fingerprint)
            features.append(clip_features(pcm.astype(np.float64) / 32768, rate))
            targets.append(int(label.label == "budgie"))
            sources.append(clip["recording_id"])
    if len(set(targets)) < 2:
        raise ValueError("Training requires both budgie and background labels")
    feature_matrix = np.asarray(features)
    target_array = np.asarray(targets)
    evaluation = evaluate(feature_matrix, target_array, np.asarray(sources))
    model = {"model_version": VERSION, "training_target": "audible budgie call within the clip",
             "clip_duration_seconds": 2, "bands_hz": BANDS_HZ, "threshold": 0.5,
             "review_batches": review_batches,
             "training_counts": {"budgie": sum(targets), "background": len(targets) - sum(targets),
                                 "excluded": len(annotations) - len(targets), "source_recordings": len(set(sources))},
             "evaluation": evaluation, "parameters": fit(feature_matrix, target_array),
             "annotations": annotations}
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".budgie-train-") as temporary:
        staged = Path(temporary) / output.name
        staged.write_text(json.dumps(model, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        staged.rename(output)
    return model
