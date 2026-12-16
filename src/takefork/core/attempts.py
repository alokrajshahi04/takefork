"""A conservative state machine on source PTS, not a classifier of images by colour."""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Sequence
from statistics import fmean
from typing import Any

from .models import (
    Attempt,
    Observation,
    ObservationLike,
    Pair,
    Review,
    Spans,
    normalized_spans,
    observations_at_pts,
)

YES, NO = 0.8, 0.2
CONFIRM_MS, MIN_HOLD_MS, HOLD_MS = 1500, 2000, 4000
AttemptData = dict[str, Any]


def _yes(row: Observation, key: str) -> bool:
    value = row.scores.get(key)
    return value is not None and value >= YES


def _terminal(row: Observation) -> bool:
    return _yes(row, "success") or _yes(row, "error")


def _confirmed(rows: Sequence[Observation], key: str) -> list[Observation]:
    """Require agreement at two distinct PTS. A single .99 is still provisional."""
    prior = None
    result: list[Observation] = []
    for row in rows:
        value = row.scores.get(key)
        if value is not None and value <= NO:
            prior = None
        if _yes(row, key):
            if prior is not None and 0 < row.timestamp_ms - prior.timestamp_ms <= CONFIRM_MS:
                if not result or result[-1] is not prior:
                    result.append(prior)
                result.append(row)
            prior = row
    return result


def _similarity(a: str, b: str) -> float | None:
    if not a or len(a) != len(b) or len(a) > 128:
        return None
    try:
        distance = (int(a, 16) ^ int(b, 16)).bit_count()
    except ValueError:
        return None
    return 1 - distance / (4 * len(a))


def _idle(rows: Sequence[Observation], outcome_ms: int) -> float | None:
    elapsed = outcome_ms - rows[0].timestamp_ms
    if elapsed <= 0:
        return None
    duplicate_ms = 0
    comparable = False
    for a, b in itertools.pairwise(rows):
        if b.timestamp_ms > outcome_ms:
            break
        similarity = _similarity(a.phash, b.phash)
        if similarity is None and a.frame_hash and b.frame_hash:
            similarity = float(a.frame_hash == b.frame_hash)
        if similarity is not None:
            comparable = True
            if similarity >= 0.97 and not _yes(a, "waiting") and not _yes(b, "action"):
                duplicate_ms += b.timestamp_ms - a.timestamp_ms
    return duplicate_ms / elapsed if comparable else None


def _attempt(rows: Sequence[Observation], end: int, identifier: str, sample: bool) -> AttemptData:
    start = rows[0].timestamp_ms
    action = next((r for r in rows if _yes(r, "action")), None)
    anchor = action.timestamp_ms if action else None
    relevant = [r for r in rows if anchor is None or r.timestamp_ms >= anchor]
    successes = _confirmed(relevant, "success")
    errors = _confirmed(relevant, "error")
    proof = successes or errors
    conflicting = bool(
        any(r.conflict for r in rows)
        or (successes and any(_yes(r, "error") for r in relevant))
        or (errors and any(_yes(r, "success") for r in relevant))
        or any(_yes(r, "success") and _yes(r, "error") for r in rows)
    )
    outcome_ms = proof[0].timestamp_ms if proof and not conflicting else None
    reason: str | None = None
    if conflicting:
        reason = "Conflicting observations. Check the result in the source."
    elif action is None:
        reason = "No reliable action marker. Set one after checking the source."
    elif not any(_yes(r, "task_start") and r.timestamp_ms < action.timestamp_ms for r in rows):
        reason = "The start of the task was not observed."
    elif not proof:
        reason = "No confirmed outcome at two distinct frames. A wait is not evidence of failure."
    elif any(_terminal(r) and r.timestamp_ms < action.timestamp_ms for r in rows):
        reason = "A result was already visible before the action."

    uncertainty = None
    score = None
    if outcome_ms is not None:
        end = min(end, outcome_ms + HOLD_MS)
        if successes and not reason:
            # Never pad a brief flash with unrelated frames merely to create
            # a long-looking demo. The user can approve it after inspection.
            gone = next(
                (
                    r.timestamp_ms
                    for r in relevant
                    if r.timestamp_ms > outcome_ms
                    and r.scores.get("success") is not None
                    and (r.scores["success"] or 0) <= NO
                ),
                None,
            )
            if gone is not None:
                end = min(end, gone)
            if end - outcome_ms < MIN_HOLD_MS:
                reason = "Less than two seconds of readable result. Check this take manually."
        proof = [r for r in proof if r.timestamp_ms < end]
        prior = max(
            (r.timestamp_ms for r in relevant if r.timestamp_ms < outcome_ms and not _terminal(r)),
            default=anchor if anchor is not None else start,
        )
        uncertainty = (prior, outcome_ms)
    score_rows = [r for r in rows if r.timestamp_ms < end]
    scores: dict[str, float | None] = {}
    for detector in sorted({name for row in score_rows for name in row.scores}):
        values = [
            v
            for r in (proof if detector in ("success", "error") and proof else score_rows)
            if (v := r.scores.get(detector)) is not None
        ]
        scores[detector] = round(fmean(values), 6) if values else None
    if successes and outcome_ms is not None and not reason:
        idle = _idle(rows, outcome_ms)
        clarity = scores.get("clear")
        success = scores.get("success")
        if success is None or clarity is None or idle is None:
            reason = "Missing clarity or motion evidence. Review this take manually."
        elif clarity < YES:
            reason = "The result may be obstructed. Check this take manually."
        else:
            score = round(0.55 * success + 0.30 * clarity + 0.15 * (1 - idle), 6)
    result = Attempt(
        id=identifier,
        start_ms=start,
        end_ms=end,
        anchor_ms=anchor,
        outcome_ms=outcome_ms,
        outcome="unknown" if reason else ("success" if successes else "error"),
        task_id=next((r.task_id for r in rows if r.task_id), ""),
        score=score,
        review_reason=reason,
        scores=scores,
        evidence_ids=[f"{r.run_id}:{r.timestamp_ms}" for r in proof],
        uncertainty_ms=uncertainty,
        marker_source="sample" if sample else "estimated",
    ).model_dump(mode="json")
    result["label"] = {
        "success": "Success confirmed",
        "error": "Failure confirmed",
        "unknown": "Needs review",
    }[result["outcome"]]
    if (
        result["outcome"] == "error"
        and anchor is not None
        and outcome_ms is not None
        and (start > anchor - 5000 or end < outcome_ms + 3000)
    ):
        result["warning"] = "Short evidence context: the attempt boundary limits this clip."
    return result


def _groups(rows: list[Observation], end: int) -> Iterable[tuple[list[Observation], int]]:
    """Start at setup, reset at task boundaries; a second action may start a new run."""
    active: list[Observation] = []
    task_id = ""
    had_action = False
    had_result = False
    previous_action = False
    for i, row in enumerate(rows):
        at = row.timestamp_ms
        starts = _yes(row, "task_start")
        action = _yes(row, "action")
        terminal = _terminal(row)
        next_row = rows[i + 1] if i + 1 < len(rows) else None
        reset = _yes(row, "reset") and (
            (row.scores.get("reset") or 0) >= 0.95
            or (
                next_row is not None
                and next_row.timestamp_ms - at <= CONFIRM_MS
                and (_yes(next_row, "reset") or _yes(next_row, "task_start"))
            )
        )
        changed = bool(task_id and row.task_id and row.task_id != task_id)
        restarted = bool(
            had_result and ((starts and not terminal) or (action and not previous_action))
        )
        if active and (reset or changed or restarted):
            if had_action or had_result:
                yield active, at
            active = []
            task_id = ""
            had_action = had_result = False
        previous_action = action
        if reset and not (action or starts):
            continue
        if not active and not (starts or action or terminal or _yes(row, "waiting")):
            continue
        active.append(row)
        task_id = row.task_id or task_id
        had_action = had_action or action
        had_result = had_result or terminal
    if active:
        yield active, end


def _pre_hashes(a: AttemptData, rows: list[Observation]) -> list[tuple[int, str]]:
    return [
        (r.timestamp_ms - a["anchor_ms"], r.phash)
        for r in rows
        if a["start_ms"] <= r.timestamp_ms < a["anchor_ms"] and r.phash
    ][-16:]


def _pre_match(a: list[tuple[int, str]], b: list[tuple[int, str]]) -> float | None:
    # Pair two different source PTS on *each* side. Never match a single poster twice.
    free = list(b)
    scores = []
    for relative, phash in reversed(a):
        if not free:
            break
        other = min(free, key=lambda tup: abs(tup[0] - relative))
        if abs(relative - other[0]) > 750:
            continue
        distance = _similarity(phash, other[1])
        if distance is None:
            continue
        free.remove(other)
        scores.append(distance)
        if len(scores) == 2:
            return fmean(scores)
    return None


def make_pair(
    left: AttemptData, right: AttemptData, *, manual: bool = False, similarity: float | None = None
) -> dict[str, Any]:
    """The first *observed* difference is only known when both sides have terminal evidence."""
    a, b = left["anchor_ms"], right["anchor_ms"]
    if a is None or b is None or left["id"] == right["id"]:
        raise ValueError("Select two different takes with action markers")
    lo = max(left["start_ms"] - a, right["start_ms"] - b)
    hi = min(left["end_ms"] - a, right["end_ms"] - b)
    if lo >= hi:
        raise ValueError("The two takes have no shared source time")
    different = {left.get("outcome"), right.get("outcome")} == {"success", "error"}
    divergence = None
    offset = None
    if different and left.get("outcome_ms") is not None and right.get("outcome_ms") is not None:
        candidate = max(left["outcome_ms"] - a, right["outcome_ms"] - b)
        if lo <= candidate < hi:
            offset = candidate
            lower_a = (left.get("uncertainty_ms") or [left["outcome_ms"]])[0] - a
            lower_b = (right.get("uncertainty_ms") or [right["outcome_ms"]])[0] - b
            divergence = (min(offset, max(lo, lower_a, lower_b)), offset)
    return Pair(
        left=left["id"],
        right=right["id"],
        offset_ms=offset,
        similarity=similarity,
        confirmed=manual,
        min_offset_ms=lo,
        max_offset_ms=hi,
        divergence_ms=divergence,
    ).model_dump(mode="json")


def _pair(
    attempts: list[AttemptData], rows: list[Observation]
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    errors = [a for a in attempts if a["outcome"] == "error"]
    wins = [a for a in attempts if a["outcome"] == "success"]
    if not errors or not wins:
        return None, []
    candidate_hashes = {a["id"]: _pre_hashes(a, rows) for a in errors + wins}
    # A shared submit button alone does not make two forms the same task.
    # Check the first visible setup state separately from the aligned ending.
    setup = {
        a["id"]: next(
            (
                r.phash
                for r in rows
                if a["start_ms"] <= r.timestamp_ms < a["anchor_ms"]
                and _yes(r, "task_start")
                and r.phash
            ),
            "",
        )
        for a in errors + wins
    }
    candidates = []
    for failure in errors:
        for success in wins:
            if failure["task_id"] != success["task_id"]:
                continue
            initial = _similarity(setup[failure["id"]], setup[success["id"]])
            if initial is None or initial < 0.85:
                continue
            similarity = _pre_match(
                candidate_hashes[failure["id"]], candidate_hashes[success["id"]]
            )
            if similarity is None:
                continue
            candidate = make_pair(failure, success, similarity=similarity)
            if candidate["offset_ms"] is not None:
                candidates.append(candidate)
    candidates.sort(key=lambda p: -p["similarity"])
    if not candidates or candidates[0]["similarity"] < 0.85:
        return None, []
    if len(candidates) > 1 and candidates[0]["similarity"] - candidates[1]["similarity"] < 0.10:
        return None, candidates[:8]
    return candidates[0], []


def update_outputs(review: dict[str, Any]) -> None:
    """Derive output intervals only from the current review, never from stale cached files."""
    attempts = review["attempts"]
    manual = [a for a in attempts if a.get("decision") == "use_for_demo"]
    approved = [
        a
        for a in attempts
        if not a.get("decision")
        and a.get("outcome") == "success"
        and not a.get("review_reason")
        and a.get("anchor_ms") is not None
        and a.get("outcome_ms") is not None
        and (a.get("score") is not None or str(review.get("origin", "")).startswith("sample"))
    ]
    selected = manual or sorted(approved, key=lambda x: (-(x.get("score") or 0), x["start_ms"]))
    outputs = []
    review["recommended_id"] = selected[0]["id"] if selected else None
    if selected:
        demo = selected[0]
        outputs.append(
            {
                "file": "demo.mp4",
                "source": demo["id"],
                "range_ms": [demo["start_ms"], demo["end_ms"]],
            }
        )
    for attempt in attempts:
        start, end = attempt["start_ms"], attempt["end_ms"]
        decision = attempt.get("decision")
        failure = (
            attempt.get("outcome") == "error"
            and not attempt.get("review_reason")
            and attempt.get("anchor_ms") is not None
            and attempt.get("outcome_ms") is not None
        )
        if decision != "save_as_evidence" and not (failure and decision is None):
            continue
        if failure and not attempt.get("trimmed"):
            # Explicitly confirming an existing failure must not widen its
            # previewed bounds. Only a deliberate trim changes that range.
            start = max(start, attempt["anchor_ms"] - 5000)
            end = min(end, attempt["outcome_ms"] + 3000)
        outputs.append(
            {
                "file": f"evidence/attempt-{attempt['id']}.mp4",
                "source": attempt["id"],
                "range_ms": [start, end],
            }
        )
    review["outputs"] = outputs


def build_review(
    observations: Iterable[ObservationLike],
    duration_ms: int,
    *,
    included: Spans | None = None,
    run_id: str = "",
    origin: str = "live",
    unscanned: Spans | None = None,
) -> dict[str, Any]:
    """Derive a portable, editable review; no fixture-specific timestamps or model calls."""
    spans = normalized_spans(duration_ms, included)
    rows = observations_at_pts(observations)
    if run_id:
        rows = [r.model_copy(update={"run_id": run_id}) if not r.run_id else r for r in rows]
    attempts: list[AttemptData] = []
    gaps: list[list[int]] = []
    # A failed request and a wider cancellation may report overlapping gaps.
    # Validate each range and union them before removing missing coverage.
    raw_gaps = (
        [] if unscanned is None else [normalized_spans(duration_ms, [gap])[0] for gap in unscanned]
    )
    for lo, hi in sorted(raw_gaps):
        if gaps and lo <= gaps[-1][1]:
            gaps[-1][1] = max(gaps[-1][1], hi)
        else:
            gaps.append([lo, hi])
    scanned = spans
    for lo, hi in gaps:
        scanned = [
            [a, b]
            for start, end in scanned
            for a, b in ((start, min(end, lo)), (max(start, hi), end))
            if a < b
        ]
    for lo, hi in scanned:
        active = [r for r in rows if lo <= r.timestamp_ms < hi]
        for group, end in _groups(active, hi):
            idx = len(attempts)
            identifier = chr(ord("a") + idx) if idx < 26 else f"take-{idx + 1}"
            attempts.append(_attempt(group, end, identifier, origin.startswith("sample")))
    pair, suggestions = _pair(attempts, rows)
    review = Review(
        duration_ms=duration_ms,
        origin=origin,
        run_id=run_id,
        included=[(lo, hi) for lo, hi in spans],
        unscanned=[(lo, hi) for lo, hi in gaps],
        attempts=[],
    ).model_dump(mode="json")
    review.update(attempts=attempts, pair=pair, suggestions=suggestions)
    update_outputs(review)
    return review
