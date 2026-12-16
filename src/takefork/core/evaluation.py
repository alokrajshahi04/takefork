"""Offline scoring for independently labeled recordings. Never contacts a provider.

Use evaluate_many for micro-averages across a dataset; evaluate is a convenience
for one case. Missing denominators are None, never perfect or zero by convention.
Manual edits must not be presented as unedited model quality.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

Record = dict[str, Any]
Case = tuple[Record, Record, list[list[int]] | None]
_GROUPS = ("events", "errors", "pairs")


def _ratio(n: int, d: int) -> float | None:
    return n / d if d else None


def _empty() -> Record:
    result: Record = {
        k: {"correct": 0, "predicted": 0, "expected": 0, "missed_covered": 0, "missed_unscanned": 0}
        for k in _GROUPS
    }
    result.update(recordings=0, attempts=0, needs_review=0, false_successes=0)
    return result


def _events(record: Record) -> list[Record]:
    rows = [a for a in record["attempts"] if a["outcome"] in ("success", "error")]
    if any(type(a.get("outcome_ms")) is not int or a["outcome_ms"] < 0 for a in rows):
        raise ValueError("Label every terminal outcome with its source onset")
    if len({a["id"] for a in record["attempts"]}) != len(record["attempts"]):
        raise ValueError("Expected unique attempt IDs")
    return sorted(rows, key=lambda a: a["outcome_ms"])


def _pairs(record: Record) -> list[Record]:
    if "pairs" in record:
        return record["pairs"]
    return [record["pair"]] if record.get("pair") else []


def _single(
    expected: Record, actual: Record, unscanned: list[list[int]] | None, tolerance_ms: int
) -> Record:
    if actual.get("edits") or any(a.get("decision") or a.get("manual") for a in actual["attempts"]):
        raise ValueError("Evaluate an unedited run; a manual decision is not a model prediction")
    if (
        expected.get("duration_ms")
        and actual.get("duration_ms")
        and expected["duration_ms"] != actual["duration_ms"]
    ):
        raise ValueError("Reference and observed recordings have different durations")
    if (
        expected.get("source_sha256")
        and actual.get("source_sha256")
        and expected["source_sha256"] != actual["source_sha256"]
    ):
        raise ValueError("Reference and observed recordings have different content hashes")
    rows, detections = _events(expected), _events(actual)
    missed_spans = actual.get("unscanned", []) if unscanned is None else unscanned
    result = _empty()
    result["recordings"] = 1
    result["attempts"] = len(actual["attempts"])
    result["needs_review"] = sum(
        1 for a in actual["attempts"] if a["outcome"] == "unknown" or a.get("review_reason")
    )

    def skipped(truth: Record) -> bool:
        return any(lo <= truth["outcome_ms"] < hi for lo, hi in missed_spans)

    observed_tasks = {a.get("task_id") or actual.get("task_id") for a in detections}
    single_task = (
        len(observed_tasks) <= 1
        and not any(a.get("task_id") for a in rows)
        and not expected.get("task_id")
        and (
            not expected.get("task")
            or not actual.get("task")
            or expected["task"].strip().casefold() == actual["task"].strip().casefold()
        )
    )

    def same_task(label: Record, observed: Record) -> bool:
        # Single-task files need no per-attempt tag; multi-task labels do.
        identity = label.get("task_id") or expected.get("task_id")
        return single_task or bool(
            identity and identity == (observed.get("task_id") or actual.get("task_id"))
        )

    matched: dict[str, str] = {}
    used: set[str] = set()
    # Sorted earliest-feasible matching is one-to-one and maximizes cardinality
    # for points with a fixed tolerance, independently per outcome and task.
    for found in detections:
        outcome = found["outcome"]
        result["events"]["predicted"] += 1
        if outcome == "error":
            result["errors"]["predicted"] += 1
        if outcome == "success" and any(
            a["outcome"] == "error"
            and same_task(a, found)
            and a.get("start_ms", a["outcome_ms"] - tolerance_ms)
            <= found["outcome_ms"]
            < a.get("end_ms", a["outcome_ms"] + tolerance_ms + 1)
            for a in rows
        ):
            result["false_successes"] += 1
        for truth in rows:
            if truth["id"] in used or skipped(truth) or not same_task(truth, found):
                continue
            if (
                truth["outcome"] == outcome
                and abs(truth["outcome_ms"] - found["outcome_ms"]) <= tolerance_ms
            ):
                used.add(truth["id"])
                matched[found["id"]] = truth["id"]
                break
    for truth in rows:
        groups = ["events"] + (["errors"] if truth["outcome"] == "error" else [])
        for group in groups:
            bucket = result[group]
            bucket["expected"] += 1
            if truth["id"] in used:
                bucket["correct"] += 1
            else:
                bucket["missed_unscanned" if skipped(truth) else "missed_covered"] += 1

    by_id = {row["id"]: row for row in rows}
    eligible: dict[frozenset[str], bool] = {}
    for pair in _pairs(expected):
        ids = frozenset((pair["left"], pair["right"]))
        if (
            not ids.issubset(by_id)
            or len(ids) != 2
            or ids in eligible
            or {by_id[t]["outcome"] for t in ids} != {"success", "error"}
        ):
            raise ValueError("Label each eligible failure/success pair exactly once")
        eligible[ids] = any(skipped(by_id[t]) for t in ids)
    pairs = result["pairs"]
    pairs["expected"] = len(eligible)
    for pair in _pairs(actual):
        pairs["predicted"] += 1
        if pair["left"] not in matched or pair["right"] not in matched:
            continue
        ids = frozenset((matched[pair["left"]], matched[pair["right"]]))
        if ids in eligible:
            pairs["correct"] += 1
            del eligible[ids]
    pairs["missed_unscanned"] = sum(eligible.values())
    pairs["missed_covered"] = len(eligible) - pairs["missed_unscanned"]
    return result


def evaluate_many(cases: Iterable[Case], *, tolerance_ms: int = 1000) -> Record:
    """Aggregate counts, not averages of per-clip ratios. No cross-file matching."""
    if type(tolerance_ms) is not int or tolerance_ms < 0:
        raise ValueError("Expected a non-negative time tolerance in milliseconds")
    totals = _empty()
    modes: set[str] = set()
    for expected, actual, unscanned in cases:
        mode = actual.get("origin", "unspecified")
        modes.add(mode)
        if len(modes) > 1:
            raise ValueError("Do not aggregate hand-label replay and live predictions")
        one = _single(expected, actual, unscanned, tolerance_ms)
        for key, value in one.items():
            if key in _GROUPS:
                for count, n in value.items():
                    totals[key][count] += n
            else:
                totals[key] += value
    for group in _GROUPS:
        bucket = totals[group]
        bucket["precision"] = _ratio(bucket["correct"], bucket["predicted"])
        bucket["recall"] = _ratio(bucket["correct"], bucket["expected"])
    totals["pairs"]["coverage"] = totals["pairs"]["recall"]
    totals["pairs"]["minimum_pair_count_met"] = totals["pairs"]["predicted"] >= 10
    totals["pairs"]["sufficient_for_precision_claim"] = (
        modes == {"live"} and totals["pairs"]["minimum_pair_count_met"]
    )
    totals["review_rate"] = _ratio(totals["needs_review"], totals["attempts"])
    totals["origin"] = next(iter(modes), None)
    totals["tolerance_ms"] = tolerance_ms
    return totals


def evaluate(
    expected: Record,
    actual: Record,
    *,
    unscanned: list[list[int]] | None = None,
    tolerance_ms: int = 1000,
) -> Record:
    return evaluate_many([(expected, actual, unscanned)], tolerance_ms=tolerance_ms)
