"""Optimistic, reversible review edits. The detector observations are never edited."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from .attempts import make_pair, update_outputs
from .models import Attempt, RevisionConflict, normalized_spans

Record = dict[str, Any]
CHOICES = {"use_for_demo", "save_as_evidence", "needs_review", "ignore"}


def _ms(edit: Mapping[str, Any], key: str) -> int:
    value = edit.get(key)
    if type(value) is not int or value < 0:
        raise ValueError(f"{key} must be non-negative integer milliseconds")
    return value


def _find(review: Record, ident: str | None) -> Record:
    for row in review["attempts"]:
        if row["id"] == ident:
            return row
    raise ValueError("Attempt not found; reload the current review")


def _assert_ranges(review: Record) -> None:
    spans = normalized_spans(review["duration_ms"], review.get("included"))
    previous = 0
    known: set[str] = set()
    for data in review["attempts"]:
        take = Attempt.model_validate(data)
        if take.id in known or take.start_ms < previous:
            raise ValueError("Attempt ranges cannot overlap or repeat an ID")
        if not any(lo <= take.start_ms < take.end_ms <= hi for lo, hi in spans):
            raise ValueError("Every attempt must fit within an included interval")
        known.add(take.id)
        previous = take.end_ms


def _refresh_pair(review: Record) -> None:
    pair = review.get("pair")
    if not pair:
        return
    try:
        left, right = _find(review, pair["left"]), _find(review, pair["right"])
        if any(t.get("decision") in ("ignore", "needs_review") for t in (left, right)):
            review["pair"] = None
            return
        review["pair"] = make_pair(
            left, right, manual=pair.get("confirmed", False), similarity=pair.get("similarity")
        )
    except ValueError:
        review["pair"] = None


def _reset_decision(take: Record, reason: str) -> None:
    take.update(
        outcome="unknown",
        outcome_ms=None,
        uncertainty_ms=None,
        score=None,
        scores={},
        evidence_ids=[],
        review_reason=reason,
        label="Needs review",
        decision="needs_review",
        manual=True,
    )
    for attr in ("warning", "trimmed"):
        take.pop(attr, None)


def _set_bounds(take: Record, start: int, end: int) -> None:
    take.update(start_ms=start, end_ms=end, manual=True, trimmed=True)
    if take.get("anchor_ms") is not None and not start <= take["anchor_ms"] < end:
        take["anchor_ms"] = None
        _reset_decision(take, "The previous action is outside this trim. Check the take.")
    if take.get("outcome_ms") is not None and not start <= take["outcome_ms"] < end:
        _reset_decision(take, "The previous outcome is outside this trim. Check the take.")


def _mutate(review: Record, edit: Record) -> None:
    op = edit["op"]
    items = review["attempts"]
    if op == "add":
        marker = edit.get("anchor_ms")
        if marker is not None:
            _ms(edit, "anchor_ms")
        take = Attempt(
            id=edit["new_id"],
            start_ms=_ms(edit, "start_ms"),
            end_ms=_ms(edit, "end_ms"),
            anchor_ms=marker,
            marker_source="manual",
        ).model_dump(mode="json")
        _reset_decision(take, "Manually marked range. Choose how to use it.")
        decision = edit.get("decision")
        if decision is not None:
            if decision not in ("use_for_demo", "save_as_evidence"):
                raise ValueError("Choose demo or evidence for the new clip")
            if decision == "use_for_demo":
                for other in items:
                    if other.get("decision") == decision:
                        other["decision"] = None
            take.update(decision=decision, review_reason=None, label=None)
        items.append(take)
        items.sort(key=lambda row: row["start_ms"])
        return
    if op == "pair":
        left, right = _find(review, edit.get("left")), _find(review, edit.get("right"))
        review["pair"] = make_pair(left, right, manual=True)
        return
    if op == "unpair":
        review["pair"] = None
        return
    take = _find(review, edit.get("id"))
    if op in CHOICES:
        if op == "use_for_demo":
            for other in items:
                if other.get("decision") == op:
                    other["decision"] = None
        take.update(decision=op, manual=True)
    elif op == "move_anchor":
        take.update(anchor_ms=_ms(edit, "at_ms"), marker_source="manual", manual=True)
    elif op == "trim":
        _set_bounds(take, _ms(edit, "start_ms"), _ms(edit, "end_ms"))
    elif op == "split":
        at = _ms(edit, "at_ms")
        if not take["start_ms"] < at < take["end_ms"]:
            raise ValueError("Split inside an attempt, not at a boundary")
        second = deepcopy(take)
        second["id"] = edit["new_id"]
        _set_bounds(take, take["start_ms"], at)
        _set_bounds(second, at, second["end_ms"])
        for part in (take, second):
            _reset_decision(part, "Review both parts after a split.")
        items.insert(items.index(take) + 1, second)
    elif op == "merge":
        idx = items.index(take)
        if idx + 1 >= len(items):
            raise ValueError("There is no following attempt to merge")
        other = items[idx + 1]
        if edit.get("right", other["id"]) != other["id"]:
            raise ValueError("Merge only consecutive attempts")
        if take.get("task_id") and other.get("task_id") and take["task_id"] != other["task_id"]:
            raise ValueError("Cannot merge different tasks")
        # Persist the neighbor too. A rescan could insert another attempt.
        edit["right"] = other["id"]
        take["end_ms"] = other["end_ms"]
        if take.get("anchor_ms") is None:
            take["anchor_ms"] = other.get("anchor_ms")
        _reset_decision(take, "Check the merged interval before using it.")
        items.pop(idx + 1)
    else:
        raise ValueError("Unknown edit operation")
    _refresh_pair(review)


def _active(edits: list[Record]) -> list[Record]:
    undone = {e.get("undid") for e in edits if e["op"] == "undo"}
    return [e for e in edits if e["op"] != "undo" and e["edit_id"] not in undone]


def _patch(rows: list[Record], from_items: list[Record], to_items: list[Record]) -> list[Record]:
    affected = {t["id"] for t in from_items + to_items}
    result = [row for row in rows if row["id"] not in affected] + deepcopy(to_items)
    return sorted(result, key=lambda t: t["start_ms"])


def _delta(before: Record, after: Record, command: Record) -> Record:
    old = {a["id"]: a for a in before["attempts"]}
    new = {a["id"]: a for a in after["attempts"]}
    # Pairing only changes pair metadata. Keep its participants as time-based
    # references anyway, or a later rescan could pair unrelated ordinal IDs.
    pair = None
    if command["op"] == "pair":
        pair = after.get("pair")
    elif command["op"] == "unpair":
        pair = before.get("pair")
    refs = {pair["left"], pair["right"]} if pair else set()
    return {
        "command": command,
        "before": [deepcopy(t) for k, t in old.items() if k in refs or new.get(k) != t],
        "after": [deepcopy(t) for k, t in new.items() if k in refs or old.get(k) != t],
        "pair_before": deepcopy(before.get("pair")),
        "pair_after": deepcopy(after.get("pair")),
    }


def _identify(result: Record, original: Record) -> str:
    """Conservatively remap ordinal IDs by the source interval, task and markers."""
    start, end = original["start_ms"], original["end_ms"]
    if not any(lo <= start < end <= hi for lo, hi in result["included"]):
        raise ValueError("Part of the source range was excluded")
    choices = []
    for target in result["attempts"]:
        if (
            original.get("task_id")
            and target.get("task_id")
            and original["task_id"] != target["task_id"]
        ):
            continue
        lo, hi = target["start_ms"], target["end_ms"]
        overlap = min(end, hi) - max(start, lo)
        # Do not apply a decision to a tiny surviving slice or a much larger
        # merged attempt that now contains unrelated source material.
        if 2 * overlap < max(end - start, hi - lo):
            continue
        if any(
            original.get(key) is not None and not lo <= original[key] < hi
            for key in ("anchor_ms", "outcome_ms")
        ):
            continue
        choices.append(target["id"])
    if len(choices) != 1:
        raise ValueError("The original source no longer maps to a single attempt")
    return choices[0]


def apply_edit(review: Record, edit: Record, expected_revision: int | None = None) -> Record:
    """Apply a single typed operation to a copy. Failed changes have no side effects."""
    revision = review.get("revision", 0)
    if expected_revision is not None and (
        type(expected_revision) is not int or expected_revision != revision
    ):
        raise RevisionConflict("The review changed. Reload it before editing.")
    if not isinstance(edit, dict) or not isinstance(edit.get("op"), str):
        raise ValueError("Expected an edit operation")  # noqa: TRY004 - user input maps to 4xx
    command = {
        k: v
        for k, v in edit.items()
        if k
        in {"op", "id", "start_ms", "end_ms", "left", "right", "at_ms", "anchor_ms", "decision"}
    }
    note = edit.get("note")
    if note is not None and (not isinstance(note, str) or len(note) > 1000):
        raise ValueError("Use a text note up to 1000 characters")
    op = command["op"]
    next_review = deepcopy(review)
    events = next_review.setdefault("edits", [])
    history = _active(events)
    event: Record = {
        "edit_id": uuid4().hex,
        "revision": revision + 1,
        "actor": "user",
        "at": datetime.now(UTC).isoformat(),
        "op": op,
        "note": note,
    }
    if op == "undo":
        if not history:
            raise ValueError("No manual edit to undo")
        previous = history[-1]
        next_review["attempts"] = _patch(
            next_review["attempts"], previous["after"], previous["before"]
        )
        next_review["pair"] = previous["pair_before"]
        event["undid"] = previous["edit_id"]
    else:
        if op in ("split", "add"):
            command["new_id"] = "m-" + uuid4().hex[:12]
        _mutate(next_review, command)
    _assert_ranges(next_review)
    event.update(_delta(review, next_review, command))
    events.append(event)
    next_review["revision"] = revision + 1
    next_review["can_undo"] = bool(_active(events))
    next_review["suggestions"] = []
    update_outputs(next_review)
    return next_review


def reconcile_review(previous_review: Record, newly_built_review: Record) -> Record:
    """Reapply manual intent to a rescan, retaining unmappable edits for inspection.

    Never identify a take by ID alone: ordinal IDs may be reused after a rescan.
    """
    result = deepcopy(newly_built_review)
    result["revision"] = previous_review.get("revision", 0) + 1
    conflicts = deepcopy(previous_review.get("conflicts", []))
    applied = []
    for event in _active(previous_review.get("edits", [])):
        try:
            replacements = {a["id"]: _identify(result, a) for a in event["before"]}
            command = deepcopy(event["command"])
            for key in ("id", "left", "right"):
                if key in command:
                    command[key] = replacements[command[key]]
            if command["op"] == "unpair" and result.get("pair"):
                pair = result["pair"]
                if {pair["left"], pair["right"]} != set(replacements.values()):
                    raise ValueError("Unpair no longer refers to the same takes")
            fresh = deepcopy(result)
            _mutate(fresh, command)
            fresh["suggestions"] = []
            _assert_ranges(fresh)
        except (KeyError, ValueError):
            conflicts.append(
                {"edit": deepcopy(event), "reason": "Source or included ranges changed."}
            )
            continue
        rebased = deepcopy(event)
        rebased.update(_delta(result, fresh, command))
        applied.append(rebased)
        result = fresh
    result.update(conflicts=conflicts, edits=applied, can_undo=bool(applied))
    update_outputs(result)
    return result
