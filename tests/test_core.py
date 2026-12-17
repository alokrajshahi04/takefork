"""T02–04, T09 and T10. Hand-labeled outcomes, never a Gemini score claim."""

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from takefork.core import (
    Observation,
    Review,
    RevisionConflict,
    apply_edit,
    build_review,
    normalized_spans,
    parse_duration,
    query,
    reconcile_review,
)

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "sample"


def fixture():
    return json.loads((SAMPLE / "observations.json").read_text(encoding="utf-8"))


def review():
    return build_review(fixture(), 36000, run_id="fixture", origin="sample_hand_labeled")


def test_canonical_sample_is_derived_not_baked_in():
    original = review()
    Review.model_validate(original)
    expected = json.loads((SAMPLE / "manifest.json").read_text(encoding="utf-8"))
    for attempt, truth in zip(original["attempts"], expected["attempts"], strict=True):
        for key in ["id", "start_ms", "end_ms", "anchor_ms", "outcome_ms", "outcome"]:
            assert attempt[key] == truth[key]
    assert original["pair"]["offset_ms"] == 2000
    assert original["pair"]["divergence_ms"] == [1750, 2000]
    assert original["recommended_id"] == "b"
    assert original["outputs"] == [
        {"file": "demo.mp4", "source": "b", "range_ms": [18000, 32000]},
        {"file": "evidence/attempt-a.mp4", "source": "a", "range_ms": [3000, 13000]},
    ]
    assert original["attempts"][0]["evidence_ids"][0] == "fixture:10000"
    changed = fixture()
    for row in changed:
        if row["timestamp_ms"] >= 18000:
            row["timestamp_ms"] += 7000
    moved = build_review(reversed(changed), 43000)
    assert moved["outputs"][0]["range_ms"] == [25000, 39000]
    assert [a["anchor_ms"] + moved["pair"]["offset_ms"] for a in moved["attempts"]] == [
        10000,
        35000,
    ]


@pytest.mark.parametrize("idx", [0, 1])
def test_one_take_cannot_be_paired(idx):
    sub = [r for r in fixture() if int(r["timestamp_ms"] >= 18000) == idx]
    result = build_review(sub, 36000)
    assert len(result["attempts"]) == 1
    assert result["pair"] is None
    assert result["recommended_id"] == ("a" if idx else None)
    assert len(result["outputs"]) == 1
    assert result["outputs"][0]["file"] == ("demo.mp4" if idx else "evidence/attempt-a.mp4")


def test_spinner_then_late_success_not_a_failure():
    rows = fixture()
    for row in rows:
        if 28000 <= row["timestamp_ms"] < 29500:
            row["scores"].update(waiting=1, success=0)
    result = build_review(rows, 36000)
    assert result["pair"]["offset_ms"] == 3500
    assert result["attempts"][1]["outcome"] == "success"
    for row in rows:
        if 28000 <= row["timestamp_ms"] < 32000:
            row["scores"].update(waiting=1, success=0)
    unresolved = build_review(rows, 36000)
    assert unresolved["attempts"][1]["outcome"] == "unknown"
    assert unresolved["recommended_id"] is None
    assert unresolved["pair"] is None


def test_conflict_even_after_confirmed_success_is_not_safe():
    rows = fixture()
    next(row for row in rows if row["timestamp_ms"] == 30500)["scores"].update(error=1, success=0)
    result = build_review(rows, 36000)
    assert result["recommended_id"] is None
    assert "Conflicting" in result["attempts"][1]["review_reason"]
    assert result["pair"] is None


def test_missing_clarity_is_not_invented():
    rows = fixture()
    for row in rows:
        row["scores"].pop("clear", None)
    assert build_review(rows, 36000)["recommended_id"] is None


def test_two_copies_of_single_success_do_not_confirm_and_unrelated_visuals_do_not_count():
    rows = [r for r in fixture() if 18000 <= r["timestamp_ms"] <= 28000]
    rows.append(deepcopy(rows[-1]))
    assert build_review(rows, 36000)["attempts"][0]["outcome"] == "unknown"
    # Even high confidence for a visual cue cannot replace an observed task and action.
    for row in rows:
        row["scores"].update(action=0, task_start=0, error=1, success=0)
        row["scores"]["decorative_red"] = 1
    review = build_review(rows, 36000)
    assert not review["outputs"]
    assert review["attempts"][0]["review_reason"]


def test_conflicting_rescans_at_one_pts_forced_to_review():
    rows = fixture()
    second = deepcopy(rows[-20])
    second.update(timestamp_ms=29000, stage="refine")
    second["scores"].update(success=0, error=1)
    assert build_review([*rows, second], 36000)["recommended_id"] is None


@pytest.mark.parametrize("change", ["task", "form", "hashes_missing"])
def test_unrelated_or_unverifiable_attempts_do_not_pair(change):
    rows = fixture()
    for row in rows:
        if row["timestamp_ms"] >= 18000:
            if change == "task":
                row["task_id"] = "different-form"
            elif change == "form":
                row["phash"] = "ffffffffffffffff"
            else:
                del row["phash"]
    result = build_review(rows, 36000)
    assert result["pair"] is None


def test_reverse_order_and_ambiguous_multiple_retries():
    rows = fixture()
    for row in rows:
        row["timestamp_ms"] += 18000 if row["timestamp_ms"] < 18000 else -18000
    reversed_result = build_review(rows, 36000)
    assert reversed_result["pair"]["left"] == "b"
    assert reversed_result["recommended_id"] == "a"
    more = deepcopy([r for r in rows if r["timestamp_ms"] >= 18000])
    for row in more:
        row["timestamp_ms"] += 18000
    ambiguous = build_review(rows + more, 54000)
    assert ambiguous["pair"] is None
    assert len(ambiguous["suggestions"]) == 2
    assert len(ambiguous["outputs"]) == 3


def test_no_automatic_take_across_private_or_unscanned_gaps():
    rows = fixture()
    for result in (
        build_review(rows, 36000, included=[[0, 26500], [27500, 36000]]),
        build_review(rows, 36000, unscanned=[[26500, 27500]]),
    ):
        assert not result["recommended_id"]
        assert all(out["range_ms"][1] <= 26500 for out in result["outputs"])
    assert build_review(rows, 36000, included=[])["outputs"] == []


@pytest.mark.parametrize(
    "bad", [[[0, 10], [9, 20]], [[0, 0]], [[2, 1]], [[0, 11]], [[False, 5]], [[-1, 1]]]
)
def test_invalid_ranges_fail_closed(bad):
    with pytest.raises(ValueError):
        normalized_spans(10, bad)


def test_manual_anchor_undo_split_merge_and_pair():
    original = review()
    changed = apply_edit(original, {"op": "move_anchor", "id": "a", "at_ms": 7000}, 0)
    assert original["attempts"][0]["anchor_ms"] == 8000
    assert changed["outputs"][1]["range_ms"] == [2000, 13000]
    assert changed["pair"]["offset_ms"] == 3000
    assert changed["can_undo"]
    assert changed["attempts"][0]["marker_source"] == "manual"
    with pytest.raises(RevisionConflict):
        apply_edit(changed, {"op": "undo"}, 0)
    undone = apply_edit(changed, {"op": "undo"}, 1)
    assert undone["revision"] == 2 and not undone["can_undo"]
    assert undone["outputs"] == original["outputs"]
    assert undone["pair"] == original["pair"]
    split = apply_edit(undone, {"op": "split", "id": "b", "at_ms": 22000})
    assert len(split["attempts"]) == 3 and not split["recommended_id"]
    merged = apply_edit(split, {"op": "merge", "id": "b"})
    assert len(merged["attempts"]) == 2 and not merged["recommended_id"]
    restored = apply_edit(apply_edit(merged, {"op": "undo"}), {"op": "undo"})
    assert restored["attempts"] == original["attempts"]
    unpaired = apply_edit(original, {"op": "unpair"})
    assert unpaired["pair"] is None
    flipped = apply_edit(unpaired, {"op": "pair", "left": "b", "right": "a"})
    assert flipped["pair"]["left"] == "b" and flipped["pair"]["confirmed"]


def test_user_can_confirm_manual_take_without_changing_observed_result():
    manual = build_review([], 10000, included=[[100, 5000], [6000, 10000]], origin="manual")
    first = apply_edit(manual, {"op": "add", "start_ms": 100, "end_ms": 4900})
    ident = first["attempts"][0]["id"]
    demo = apply_edit(first, {"op": "use_for_demo", "id": ident})
    assert demo["outputs"][0]["range_ms"] == [100, 4900]
    assert demo["attempts"][0]["outcome"] == "unknown"
    evidence = apply_edit(demo, {"op": "save_as_evidence", "id": ident})
    assert evidence["outputs"][0]["file"] == f"evidence/attempt-{ident}.mp4"
    assert apply_edit(evidence, {"op": "ignore", "id": ident})["outputs"] == []
    with pytest.raises(ValueError):
        apply_edit(demo, {"op": "trim", "id": ident, "start_ms": 100, "end_ms": 6001})
    two = apply_edit(demo, {"op": "add", "start_ms": 6000, "end_ms": 7000})
    with pytest.raises(ValueError):
        apply_edit(two, {"op": "merge", "id": ident})


def test_edits_reconcile_or_become_conflicts_instead_of_disappearing():
    original = review()
    changed = apply_edit(original, {"op": "move_anchor", "id": "a", "at_ms": 7250})
    refreshed = reconcile_review(changed, review())
    assert refreshed["attempts"][0]["anchor_ms"] == 7250
    assert not refreshed["conflicts"]
    assert apply_edit(refreshed, {"op": "undo"})["attempts"] == original["attempts"]
    different = build_review(fixture(), 36000, included=[[18000, 36000]])
    lost = reconcile_review(changed, different)
    assert lost["attempts"][0]["anchor_ms"] == 26000
    assert lost["conflicts"][0]["edit"]["command"]["at_ms"] == 7250


@pytest.mark.parametrize(
    "edit",
    [
        {"op": "trim", "id": "a", "start_ms": 0, "end_ms": 19000},
        {"op": "move_anchor", "id": "a", "at_ms": 12000},
        {"op": "move_anchor", "id": "a", "at_ms": False},
        {"op": "split", "id": "b", "at_ms": 32000},
        {"op": "merge", "id": "b"},
        {"op": "pair", "left": "a", "right": "a"},
        {"op": "undo"},
        {"op": "foo", "id": "a"},
    ],
)
def test_invalid_edits_leave_source_intact(edit):
    original = review()
    before = deepcopy(original)
    with pytest.raises(ValueError):
        apply_edit(original, edit)
    assert original == before


def test_query_uses_same_timestamp_three_valued_logic_precedence_and_spans():
    rows = [
        {"timestamp_ms": 200, "scores": {"error": 0.95, "clear": None, "success": 0}},
        {"timestamp_ms": 300, "scores": {"error": 0.55, "clear": 1, "success": 0}},
        {"timestamp_ms": 2500, "scores": {"error": 0.98, "clear": 1, "success": 0}},
        {"timestamp_ms": 2550, "scores": {"error": 1, "clear": 1, "success": None}},
        {"timestamp_ms": 5100, "scores": {"error": 0, "clear": None, "success": 1}},
    ]
    opts: dict[str, Any] = {
        "duration_ms": 6000,
        "included": [[0, 1200], [2100, 6000]],
        "before_ms": 2000,
        "after_ms": 1000,
        "run_id": "r1",
    }
    matches = query(rows, "error >= 0.85 AND clear > 0.8", **opts)
    assert len(matches) == 1
    assert matches[0]["start_ms"] == 2100 and matches[0]["end_ms"] == 3550
    assert [m["timestamp_ms"] for m in matches[0]["matches"]] == [2500, 2550]
    assert matches[0]["run_id"] == "r1"
    assert query(rows, "error >= 0.85 AND clear > 0.8", **opts) == query(
        list(reversed(rows)), "error >= 0.85 AND clear > 0.8", **opts
    )
    assert query(rows, "error >= 0.85 OR success = 1 AND clear > 0.8", **opts)[0]["start_ms"] == 0
    grouped = query(rows, "(error >= 0.85 OR success = 1) AND clear > 0.8", **opts)
    assert len(grouped) == 1
    assert [m["timestamp_ms"] for m in grouped[0]["matches"]] == [2500, 2550]
    assert query(rows, "success = 1 OR clear = 0", **opts)[0]["start_ms"] == 3100
    assert query(rows, "clear <= 0", **opts) == []
    assert query(rows, "success == 1", duration_ms=6000)[0]["end_ms"] == 5101


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "hidden >= 0",
        "error <= 2",
        "error >= -0.1",
        "error >= 1.01",
        "error",
        "error >= NaN",
        "__import__('os')",
        "error >= 0; SELECT 1",
        "error = 0 OR 1=1",
        "error==0 AND",
        "()",
        "(error==0",
        "error==0)",
        "error.foo == 0",
        "1<error",
        "error == 0 AND (success==1 OR)",
        "(" * 4096 + "error > 0",
    ],
)
def test_untrusted_query_rejected(bad):
    with pytest.raises(ValueError):
        query(fixture(), bad, duration_ms=36000)


@pytest.mark.parametrize("bad", ["-5s", "5", "1sec", "1.0001s", "0.1ms", "NaN", "inf", "五s"])
def test_bad_duration_rejected(bad):
    with pytest.raises(ValueError):
        parse_duration(bad)


def test_exact_duration_and_unknown_probabilities():
    assert [parse_duration(x) for x in ("5s", "250ms", "0.25s", "1m", "1h")] == [
        5000,
        250,
        250,
        60000,
        3600000,
    ]
    assert Observation(timestamp_ms=0, scores={"x": None}).scores["x"] is None
    for bad in (float("inf"), float("nan"), True, 1.01, -0.01, "0.4"):
        with pytest.raises(ValueError):
            Observation.model_validate({"timestamp_ms": 0, "scores": {"x": bad}})


def test_repeated_conflicting_frame_is_unknown_even_after_replay():
    positive = {"timestamp_ms": 100, "scores": {"custom": 0.92, "clear": 1}}
    negative = {"timestamp_ms": 100, "scores": {"custom": 0.05, "clear": 1}}
    for rows in [
        [positive, negative, positive],
        [negative, positive, positive],
        [positive, positive, negative],
    ]:
        assert not query(rows, "custom >= 0.9", duration_ms=1000)
        assert not query(rows, "custom < 0.1", duration_ms=1000)
        assert query(rows, "clear >= 0.9", duration_ms=1000)
    with pytest.raises(ValueError, match="separate runs"):
        query(
            [dict(positive, run_id="one"), dict(positive, run_id="two")],
            "custom >= 0.9",
            duration_ms=1000,
        )


def test_rescan_tracks_source_even_when_earlier_take_is_removed():
    changed = apply_edit(review(), {"op": "move_anchor", "id": "b", "at_ms": 25500})
    first_removed = build_review(fixture(), 36000, included=[[18000, 36000]])
    rebased = reconcile_review(changed, first_removed)
    assert not rebased["conflicts"]
    assert rebased["attempts"][0]["id"] == "a"
    assert rebased["attempts"][0]["anchor_ms"] == 25500
    assert rebased["edits"][0]["command"]["id"] == "a"
    assert apply_edit(rebased, {"op": "undo"})["attempts"] == first_removed["attempts"]


def test_rescan_does_not_apply_manual_pair_by_reused_ordinal_ids():
    changed = apply_edit(review(), {"op": "pair", "left": "b", "right": "a"})
    original = review()
    rebased = reconcile_review(changed, original)
    assert not rebased["conflicts"] and rebased["pair"]["confirmed"]
    moved_rows = fixture()
    for row in moved_rows:
        row["timestamp_ms"] += 36000
    moved = build_review(moved_rows, 72000)
    lost = reconcile_review(rebased, moved)
    assert lost["conflicts"][0]["edit"]["op"] == "pair"
    assert lost["pair"] == moved["pair"]
    assert not lost["pair"]["confirmed"]


def test_decision_on_a_small_surviving_slice_becomes_a_conflict():
    changed = apply_edit(review(), {"op": "use_for_demo", "id": "b"})
    partial = build_review(fixture(), 36000, unscanned=[[18000, 27900]])
    rebased = reconcile_review(changed, partial)
    assert rebased["conflicts"][0]["edit"]["op"] == "use_for_demo"
    assert rebased["outputs"] == partial["outputs"]


def test_incompatible_start_state_blocks_pair_even_with_identical_submit_form():
    rows = fixture()
    for row in rows:
        if row["timestamp_ms"] == 18000:
            row["phash"] = "ffffffffffffffff"
    case = build_review(rows, 36000)
    assert [a["outcome"] for a in case["attempts"]] == ["error", "success"]
    assert not case["pair"] and not case["suggestions"]


@pytest.mark.parametrize("cut", ["end_of_source", "cue_disappeared"])
def test_brief_success_flash_cannot_fill_a_recommended_demo(cut):
    rows = fixture()
    if cut == "end_of_source":
        result = build_review(rows, 28900)
    else:
        for row in rows:
            if row["timestamp_ms"] >= 28750:
                row["scores"]["success"] = 0
        result = build_review(rows, 36000)
    assert not result["recommended_id"]
    assert "two seconds" in result["attempts"][-1]["review_reason"]
    assert not result["pair"]


def test_confirming_failure_does_not_widen_the_previewed_evidence():
    original = review()
    changed = apply_edit(original, {"op": "save_as_evidence", "id": "a"})
    assert changed["outputs"] == original["outputs"]
    trimmed = apply_edit(changed, {"op": "trim", "id": "a", "start_ms": 5000, "end_ms": 12000})
    assert trimmed["outputs"][1]["range_ms"] == [5000, 12000]


def test_overlapping_unscanned_intervals_are_unioned_without_bridging_coverage():
    result = build_review(
        fixture(), 36000, unscanned=[(27000, 30000), [26000, 28000], (30000, 31000)]
    )
    assert result["unscanned"] == [[26000, 31000]]
    assert not result["recommended_id"]


def test_manual_mark_sets_role_and_replacement_is_atomically_undoable():
    from takefork.core import apply_edit, build_review

    review = build_review([], 15_000, origin="manual")
    first = apply_edit(
        review,
        {
            "op": "add",
            "start_ms": 1000,
            "end_ms": 5000,
            "anchor_ms": 2000,
            "decision": "use_for_demo",
        },
    )
    second = apply_edit(
        first,
        {
            "op": "add",
            "start_ms": 6000,
            "end_ms": 12_000,
            "anchor_ms": 7000,
            "decision": "use_for_demo",
        },
    )
    assert second["outputs"][0]["range_ms"] == [6000, 12_000]
    assert not second["attempts"][0]["decision"]
    assert len(second["edits"]) == 2
    undone = apply_edit(second, {"op": "undo"})
    assert undone["outputs"][0]["range_ms"] == [1000, 5000]
    assert len(undone["attempts"]) == 1
