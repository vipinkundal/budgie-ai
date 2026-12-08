import numpy as np
import pytest

from budgie_ai.preprocessing.train import clip_features, evaluate, fit, load_review, score


def test_review_preserves_timing_and_empty_labels():
    labels = load_review("Example: clip-001 | budgie\nclip-001 | budgie | 0.0-0.2s\nclip-002 | empty\n")
    assert labels["clip-001"].timing_note == "0.0-0.2s"
    assert labels["clip-002"].label == "empty"
    with pytest.raises(ValueError, match="Repeated"):
        load_review("clip-001 | budgie\nclip-001 | background\n")


def test_training_scores_and_evaluates_separable_clips_by_source():
    rate = 8000
    time = np.arange(rate) / rate
    features = np.array([
        clip_features((level * np.sin(2 * np.pi * hz * time))[:, None], rate)
        for level in (0.1, 0.2, 0.3)
        for hz in (600, 2500)
    ])
    labels = np.array([0, 1, 0, 1, 0, 1])
    groups = np.array(["a", "a", "b", "b", "c", "c"])
    metrics = evaluate(features, labels, groups)
    assert metrics["true_positive"] == metrics["true_negative"] == 3
    assert metrics["balanced_accuracy"] == 1
    assert np.array_equal(score(features, fit(features, labels)) >= 0.5, labels)


def test_assumed_labels_stay_out_of_scoring_and_held_out_source_stays_out_of_training(monkeypatch):
    from budgie_ai.preprocessing import train

    features = np.arange(6, dtype=float).reshape(-1, 1)
    labels = np.array([0, 1, 1, 0, 1, 1])
    groups = np.array(["a", "a", "a", "b", "b", "b"])
    assumed = np.array([False, False, True, False, False, True])
    training_folds = []
    test_folds = []

    def record_fit(fold_features, fold_labels, confidence, *, xp):
        training_folds.append(fold_features.ravel().tolist())
        np.testing.assert_allclose(confidence, [1, 1, train.ASSUMED_POSITIVE_WEIGHT])
        return {}

    def record_score(fold_features, parameters, *, xp):
        test_folds.append(fold_features.ravel().tolist())
        return np.array([0.0, 1.0])

    monkeypatch.setattr(train, "fit", record_fit)
    monkeypatch.setattr(train, "score", record_score)
    metrics = train.evaluate(features, labels, groups, assumed)
    assert training_folds == [[3, 4, 5], [0, 1, 2]]
    assert test_folds == [[0, 1], [3, 4]]
    assert metrics["evaluated_clips"] == 4
