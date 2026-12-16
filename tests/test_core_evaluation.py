"""Published targets require a real holdout. These tests cover scoring arithmetic only."""

from copy import deepcopy

import pytest

from takefork.core.evaluation import evaluate, evaluate_many


def case():
    return {
        "origin": "example",
        "attempts": [
            {
                "id": "a",
                "task_id": "join",
                "start_ms": 0,
                "end_ms": 14000,
                "outcome": "error",
                "outcome_ms": 10000,
            },
            {
                "id": "b",
                "task_id": "join",
                "start_ms": 18000,
                "end_ms": 32000,
                "outcome": "success",
                "outcome_ms": 28000,
            },
        ],
        "pair": {"left": "a", "right": "b"},
    }


def test_matching_is_one_to_one_by_task_outcome_and_onset():
    truth = case()
    observed = case()
    observed["attempts"][0]["outcome_ms"] += 1000
    duplicate = deepcopy(observed["attempts"][0])
    duplicate["id"] = "extra"
    observed["attempts"].append(duplicate)
    metrics = evaluate(truth, observed)
    assert metrics["errors"]["precision"] == 0.5
    assert metrics["events"]["recall"] == 1
    assert metrics["pairs"]["correct"] == 1
    assert metrics["pairs"]["sufficient_for_precision_claim"] is False
    observed["attempts"][0]["outcome_ms"] += 1
    duplicate["task_id"] = "unrelated"
    broken = evaluate(truth, observed)
    assert broken["pairs"]["correct"] == 0
    assert broken["errors"]["missed_covered"] == 1
    assert broken["events"]["precision"] == 1 / 3


def test_unscanned_outcomes_count_as_misses_and_unknown_requires_review():
    observed = {"attempts": [{"id": "q", "outcome": "unknown"}]}
    metrics = evaluate(case(), observed, unscanned=[[10000, 11000]])
    assert metrics["events"]["recall"] == 0
    assert metrics["events"]["precision"] is None
    assert metrics["errors"]["missed_unscanned"] == 1
    assert metrics["events"]["missed_covered"] == 1
    assert metrics["pairs"]["missed_unscanned"] == 1
    assert metrics["review_rate"] == 1
    assert evaluate_many([])["review_rate"] is None


def test_labels_do_not_hide_false_successes_or_manual_corrections():
    fake = case()
    fake["attempts"][0]["outcome"] = "success"
    assert evaluate(case(), fake)["false_successes"] == 1
    fake["attempts"][0]["manual"] = True
    with pytest.raises(ValueError, match="unedited"):
        evaluate(case(), fake)
    with pytest.raises(ValueError, match="aggregate"):
        evaluate_many([(case(), case(), None), (case(), {**case(), "origin": "live"}, None)])


def test_multi_recording_metrics_are_micro_averaged_and_do_not_pair_across_recordings():
    blank = {"origin": "example", "attempts": []}
    metrics = evaluate_many([(case(), case(), None), (case(), blank, None), (blank, case(), None)])
    assert metrics["recordings"] == 3
    assert metrics["events"]["correct"] == 2
    assert metrics["pairs"]["precision"] == 0.5
    assert metrics["pairs"]["coverage"] == 0.5
    assert evaluate(blank, blank)["pairs"]["recall"] is None


def test_one_declared_task_may_use_an_opaque_run_hash_not_found_in_human_labels():
    expected, observed = case(), case()
    for row in expected["attempts"]:
        row.pop("task_id")
    for row in observed["attempts"]:
        row["task_id"] = "provider-hash"
    expected["task"] = "Join the waitlist"
    assert evaluate(expected, observed)["events"]["correct"] == 2
    observed["task"] = "Different task"
    assert evaluate(expected, observed)["events"]["correct"] == 0


def test_unscanned_spans_survive_review_and_different_recordings_are_refused():
    from takefork.core import build_review

    result = build_review([], 36000, unscanned=[[25000, 29000], [10000, 11000]])
    metrics = evaluate(case(), result)
    assert metrics["events"]["missed_covered"] == 0
    assert metrics["events"]["missed_unscanned"] == 2
    assert metrics["pairs"]["missed_unscanned"] == 1
    with pytest.raises(ValueError, match="content hashes"):
        evaluate({**case(), "source_sha256": "a" * 64}, {**result, "source_sha256": "b" * 64})
