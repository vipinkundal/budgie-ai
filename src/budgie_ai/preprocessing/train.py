"""Train and evaluate a first clip-level budgie call classifier."""

import hashlib
import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf

VERSION = "spectral-logistic-1"
BANDS_HZ = (300, 1000, 2000, 4000, 8000, 12000)
MIN_SCALE = 1e-6
ASSUMED_POSITIVE_WEIGHT = 0.05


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


def clip_features(samples, rate: int, *, xp=np):
    """Summarize spectral shape and dynamics across a clip's channels."""
    frame, hop = round(0.020 * rate), round(0.010 * rate)
    if len(samples) == 0 or frame < 2 or hop < 1 or not xp.isfinite(samples).all():
        raise ValueError("Invalid audio for feature extraction")
    samples = xp.pad(samples, ((0, max(0, frame - len(samples))), (0, 0)))
    frames = xp.lib.stride_tricks.sliding_window_view(samples, frame, axis=0)[::hop]
    hz = xp.fft.rfftfreq(frame, d=1 / rate)
    power = xp.square(xp.abs(xp.fft.rfft(frames * xp.hanning(frame)))).mean(axis=1)
    total = power.sum(axis=1)
    bands = xp.column_stack([power[:, (hz >= low) & (hz < high)].sum(axis=1)
                             for low, high in zip(BANDS_HZ, BANDS_HZ[1:])])
    relative = bands / xp.maximum(total[:, None], 1e-12)
    energy = 10 * xp.log10(xp.maximum(total / frame ** 2, 1e-12))
    low_energy, high_energy = xp.percentile(energy, xp.asarray([10, 90]))
    band_percentiles = xp.percentile(relative, xp.asarray([50, 90]), axis=0)
    return xp.concatenate((band_percentiles.ravel(), (high_energy - low_energy).reshape(1)))


def sigmoid(scores, *, xp=np):
    return 1 / (1 + xp.exp(-xp.clip(scores, -60, 60)))


def fit(features, labels, confidence=None, *, xp=np) -> dict:
    """Fit class-balanced L2 logistic regression from zero-initialized weights."""
    counts = xp.bincount(labels, minlength=2)
    if not counts.all():
        raise ValueError("Training requires both budgie and background labels")
    if confidence is None:
        mean = features.mean(axis=0)
        scale = xp.maximum(features.std(axis=0), MIN_SCALE)
        weight = len(labels) / (2 * counts[labels])
    else:
        mean = xp.average(features, axis=0, weights=confidence)
        variance = xp.average(xp.square(features - mean), axis=0, weights=confidence)
        scale = xp.maximum(xp.sqrt(variance), MIN_SCALE)
        weighted_counts = xp.bincount(labels, weights=confidence, minlength=2)
        weight = len(labels) * confidence / (2 * weighted_counts[labels])
    transformed = (features - mean) / scale
    # The intercept has its own column and is left unregularized.
    design = xp.column_stack((transformed, xp.ones(len(features))))
    coefficients = xp.zeros(design.shape[1])
    for _ in range(600):
        residual = weight * (sigmoid(design @ coefficients, xp=xp) - labels)
        gradient = design.T @ residual / len(labels)
        gradient[:-1] += 0.05 * coefficients[:-1]
        coefficients -= 0.05 * gradient
    return {"mean": mean.tolist(), "scale": scale.tolist(),
            "weights": coefficients[:-1].tolist(), "intercept": float(coefficients[-1])}


def score(features, parameters: dict, *, xp=np):
    transformed = (features - xp.asarray(parameters["mean"])) / xp.asarray(parameters["scale"])
    return sigmoid(transformed @ xp.asarray(parameters["weights"]) + parameters["intercept"], xp=xp)


def find_call_windows(source: Path, model_path: Path) -> Iterator[tuple[float, float]]:
    """Yield recording-relative windows that meet the pilot's call threshold."""
    model = json.loads(model_path.read_text(encoding="utf-8"))
    try:
        parameters = model["parameters"]
        threshold = float(model["threshold"])
        expected_features = 2 * (len(BANDS_HZ) - 1) + 1
        if (model["model_version"] != VERSION or tuple(model["bands_hz"]) != BANDS_HZ
                or model["clip_duration_seconds"] != 2 or not 0 < threshold < 1):
            raise ValueError("Unsupported model settings")
        for name in ("mean", "scale", "weights"):
            values = np.asarray(parameters[name], dtype=float)
            if values.shape != (expected_features,) or not np.isfinite(values).all():
                raise ValueError(f"Invalid model parameter: {name}")
        if any(value <= 0 for value in parameters["scale"]) or not np.isfinite(parameters["intercept"]):
            raise ValueError("Invalid model scale or intercept")
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"Invalid budgie call model: {model_path}") from error

    with sf.SoundFile(source) as audio:
        rate = audio.samplerate
        window = 2 * rate
        for index, samples in enumerate(audio.blocks(blocksize=window, always_2d=True)):
            offset = index * window
            features = clip_features(samples, rate)
            if score(features, parameters) >= threshold:
                yield offset / rate, (offset + len(samples)) / rate


def evaluate(features, labels: np.ndarray, groups: np.ndarray,
             assumed: np.ndarray | None = None, *, xp=np) -> dict:
    predictions = []
    skipped = []
    reviewed = np.ones(len(labels), dtype=bool) if assumed is None else ~assumed
    for group in sorted(set(groups[reviewed])):
        test = (groups == group) & reviewed
        train = groups != group
        if len(set(labels[train])) < 2:
            skipped.append(str(group))
            continue
        confidence = None if assumed is None else xp.where(xp.asarray(assumed[train]), ASSUMED_POSITIVE_WEIGHT, 1.0)
        parameters = fit(features[xp.asarray(train)], xp.asarray(labels[train]), confidence, xp=xp)
        scores = score(features[xp.asarray(test)], parameters, xp=xp)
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


def require_cuda():
    try:
        import cupy

        if not cupy.is_available():
            raise RuntimeError("No CUDA device is available")
        device = cupy.cuda.Device()
        name = cupy.cuda.runtime.getDeviceProperties(device.id)["name"].decode()
        # Exercise both kernel compilation and the FFT library before reading any training audio.
        cupy.fft.rfft(cupy.arange(16, dtype=cupy.float64)).sum().item()
    except ImportError as error:
        raise RuntimeError("CUDA training requires CuPy. Install the train-cuda12 extra for CUDA 12.") from error
    except Exception as error:
        raise RuntimeError(f"CUDA training requires a working NVIDIA GPU and CUDA Toolkit. {error}") from error
    return cupy, {"device": f"cuda:{device.id}", "name": name, "cupy_version": cupy.__version__}


def train_review_batches(reviews: Sequence[Path], output: Path, assumed_reviews: Sequence[Path] = ()) -> dict:
    reviews = [review.resolve(strict=True) for review in reviews]
    assumed_reviews = {review.resolve(strict=True) for review in assumed_reviews}
    if assumed_reviews.difference(reviews):
        raise ValueError("Each assumed review must also be included with --review")
    output = output.resolve()
    if (output.suffix.lower() != ".json" or output.exists()
            or any(output.is_relative_to(review.parent) for review in reviews)):
        raise ValueError("Choose a new .json model path outside the review batches")
    gpu, device_info = require_cuda()
    features, targets, sources, annotations = [], [], [], []
    assumed = []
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
            is_assumed = review in assumed_reviews and label.label == "budgie"
            annotation = {"batch": batch_number, "clip_id": clip["clip_id"], "label": label.label,
                          "timing_note": label.timing_note, "recording_id": clip["recording_id"]}
            if is_assumed:
                annotation["assumed"] = True
            annotations.append(annotation)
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
            samples = gpu.asarray(pcm, dtype=gpu.float64) / 32768
            features.append(clip_features(samples, rate, xp=gpu))
            targets.append(int(label.label == "budgie"))
            sources.append(clip["recording_id"])
            assumed.append(is_assumed)
    if len(set(targets)) < 2:
        raise ValueError("Training requires both budgie and background labels")
    feature_matrix = gpu.stack(features)
    target_array = np.asarray(targets)
    source_array = np.asarray(sources)
    assumed_array = np.asarray(assumed) if assumed_reviews else None
    evaluation = evaluate(feature_matrix, target_array, source_array, assumed_array, xp=gpu)
    confidence = None if assumed_array is None else gpu.where(gpu.asarray(assumed_array), ASSUMED_POSITIVE_WEIGHT, 1.0)
    model = {"model_version": VERSION, "training_target": "audible budgie call within the clip",
             "clip_duration_seconds": 2, "bands_hz": BANDS_HZ, "threshold": 0.5,
             "review_batches": review_batches,
             "training_counts": {"budgie": sum(targets), "background": len(targets) - sum(targets),
                                 "excluded": len(annotations) - len(targets), "source_recordings": len(set(sources))},
             "evaluation": evaluation,
             "parameters": fit(feature_matrix, gpu.asarray(target_array), confidence, xp=gpu),
             "training_device": device_info,
             "annotations": annotations}
    if assumed_array is not None:
        model["training_counts"]["assumed_budgie"] = sum(assumed)
        model["assumed_positive_weight"] = ASSUMED_POSITIVE_WEIGHT
        reviewed = ~assumed_array
        model["reviewed_only_evaluation"] = evaluate(feature_matrix[gpu.asarray(reviewed)], target_array[reviewed],
                                                    source_array[reviewed], xp=gpu)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".budgie-train-") as temporary:
        staged = Path(temporary) / output.name
        staged.write_text(json.dumps(model, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        staged.rename(output)
    return model
