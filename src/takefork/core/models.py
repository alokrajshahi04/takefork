"""Portable millisecond contracts. Provider payloads, filenames and key material stay outside."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Ms = Annotated[int, Field(strict=True, ge=0)]
Probability = Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]
Outcome = Literal["success", "error", "unknown"]
Decision = Literal["use_for_demo", "save_as_evidence", "needs_review", "ignore"]
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
OUTCOME_POLICY = "takefork-visual-v1"
SCHEMA_VERSION = 1


class RevisionConflict(ValueError):
    """The requested review has moved on since the client last read it."""


class Observation(BaseModel):
    """One decoded source PTS. Missing answers remain unknown, never zero."""

    model_config = ConfigDict(extra="ignore")
    timestamp_ms: Ms
    scores: dict[str, Probability | None]
    confidence: dict[str, Probability | None] = Field(default_factory=dict)
    frame_hash: str = ""
    phash: str = ""
    task_id: str = ""
    run_id: str = ""
    request_id: str = ""
    question_hashes: dict[str, str] = Field(default_factory=dict)
    stage: str = "base"
    conflict: bool = False


class Attempt(BaseModel):
    id: Identifier
    start_ms: Ms
    end_ms: Ms
    anchor_ms: Ms | None = None
    outcome_ms: Ms | None = None
    outcome: Outcome = "unknown"
    task_id: str = ""
    score: Probability | None = None
    review_reason: str | None = None
    decision: Decision | None = None
    scores: dict[str, Probability | None] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)
    uncertainty_ms: tuple[Ms, Ms] | None = None
    marker_source: Literal["estimated", "manual", "sample"] = "estimated"

    @model_validator(mode="after")
    def validate_range(self) -> Attempt:
        if self.start_ms >= self.end_ms:
            raise ValueError("An attempt must have positive duration")
        for point in (self.anchor_ms, self.outcome_ms):
            if point is not None and not self.start_ms <= point < self.end_ms:
                raise ValueError("The marker must be inside its attempt")
        if (
            self.anchor_ms is not None
            and self.outcome_ms is not None
            and self.anchor_ms > self.outcome_ms
        ):
            raise ValueError("The action cannot occur after its outcome")
        return self


class Pair(BaseModel):
    left: Identifier
    right: Identifier
    offset_ms: int | None
    similarity: Probability | None = None
    confirmed: bool = False
    min_offset_ms: int
    max_offset_ms: int
    divergence_ms: tuple[int, int] | None = None


class Clip(BaseModel):
    file: str
    source: Identifier
    range_ms: tuple[Ms, Ms]


class Review(BaseModel):
    schema_version: int = SCHEMA_VERSION
    policy_version: str = OUTCOME_POLICY
    origin: str
    duration_ms: Ms
    revision: Ms = 0
    run_id: str = ""
    included: list[tuple[Ms, Ms]]
    unscanned: list[tuple[Ms, Ms]] = Field(default_factory=list)
    attempts: list[Attempt]
    pair: Pair | None = None
    suggestions: list[dict[str, Any]] = Field(default_factory=list)
    outputs: list[Clip] = Field(default_factory=list)
    recommended_id: str | None = None
    can_undo: bool = False
    edits: list[dict[str, Any]] = Field(default_factory=list)


ObservationLike = Observation | Mapping[str, Any]
Spans = Iterable[tuple[int, int] | list[int]]


def normalized_spans(duration_ms: int, included: Spans | None) -> list[list[int]]:
    """Validate half-open included spans. Never silently widen or bridge private gaps."""
    if type(duration_ms) is not int or duration_ms <= 0:
        raise ValueError("Expected a positive duration in milliseconds")
    if included is None:
        return [[0, duration_ms]]
    result: list[list[int]] = []
    for span in included:
        if not isinstance(span, (list, tuple)) or len(span) != 2:
            raise ValueError("Each included range must have two time bounds")
        start, end = span
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= duration_ms:
            raise ValueError("Invalid included range")
        if result and start < result[-1][1]:
            raise ValueError("Included spans must be sorted and non-overlapping")
        if result and start == result[-1][1]:
            result[-1][1] = end
        else:
            result.append([start, end])
    return result


def observations_at_pts(rows: Iterable[ObservationLike]) -> list[Observation]:
    """Coalesce detector extensions and repeated frame reads, not distinct PTS.

    Prefer a refined reading for weak evidence. Opposing decisive readings at
    one timestamp are *not* a majority vote: they are conflicting evidence.
    """
    unique: dict[int, Observation] = {}
    # Once a detector has decisive evidence both ways, a repeated PTS
    # must not turn it back into a known answer.
    disputed: set[tuple[int, str]] = set()
    for item in rows:
        row = item if isinstance(item, Observation) else Observation.model_validate(item)
        tick = row.timestamp_ms
        old = unique.get(tick)
        if old is None:
            unique[tick] = row
            continue
        if old.task_id and row.task_id and old.task_id != row.task_id:
            raise ValueError("Cannot combine different tasks at a timestamp")
        if old.run_id and row.run_id and old.run_id != row.run_id:
            raise ValueError("Cannot combine observations from separate runs at one timestamp")
        conflict = row.conflict or old.conflict
        scores = dict(old.scores)
        for key, value in row.scores.items():
            if (tick, key) in disputed:
                continue
            prev = scores.get(key)
            if (
                prev is not None
                and value is not None
                and min(prev, value) <= 0.2
                and max(prev, value) >= 0.8
            ):
                disputed.add((tick, key))
                scores[key] = None
                if key in ("success", "error", "action"):
                    conflict = True
            elif prev is None or (value is not None and row.stage == "refine"):
                scores[key] = value
        unique[tick] = old.model_copy(
            update={
                "scores": scores,
                "conflict": conflict,
                "phash": row.phash or old.phash,
                "frame_hash": row.frame_hash or old.frame_hash,
                "task_id": row.task_id or old.task_id,
                "run_id": row.run_id or old.run_id,
                "confidence": {**old.confidence, **row.confidence},
                "question_hashes": {**old.question_hashes, **row.question_hashes},
            }
        )
    return [unique[tick] for tick in sorted(unique)]
