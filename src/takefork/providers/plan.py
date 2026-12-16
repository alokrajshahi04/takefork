"""Immutable consent envelope. This module does not read credentials or use a network."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .detectors import (
    BUILTINS,
    QUESTION_VERSION,
    Pack,
    ProviderError,
    clean_text,
    validate_detectors,
)

MODEL = "gemini-decision-2"
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/decisions"
ADAPTER_VERSION = "decisions-rest-v1"
SAMPLER_VERSION = "adaptive-jpeg-v1"
RESOLUTION = "high"
PRICE: dict[str, str | float] = {"as_of": "2026-12-16", "usd_per_million_input_tokens": 0.10}
DISCLOSURE = (
    "TakeFork will send selected frames, your task and the checks below to Google using "
    "your Gemini key. Frames can contain private information. Your original video stays "
    "on this device. Review the selection before continuing. The success cue and frame "
    "timestamps are also sent. No audio or automatic redaction. The project associated "
    "with your key is billed; timeouts can still incur charges. Free-tier content may be "
    "used for product improvement. Do not send confidential or personal data. Local "
    "deletion does not delete copies held by Google."
)
MAX_IMAGE = 2 * 1024 * 1024
MAX_DURATION_MS = 15 * 60 * 1000
MAX_REQUESTS = 1000
# Coverage heartbeats are 2 s apart with 250 ms allowed for probe alignment.
MAX_STEP_MS = 2250
Range = tuple[int, int]


def digest(value: Any) -> str:
    raw = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _frame_data(data: bytes | Path) -> bytes:
    if isinstance(data, Path):
        try:
            with data.open("rb") as f:
                data = f.read(MAX_IMAGE + 1)
        except OSError:
            raise ProviderError(
                "stale_frame", "Frame unavailable; prepare a new local plan."
            ) from None
    if (
        not isinstance(data, bytes)
        or not data.startswith(b"\xff\xd8\xff")
        or not data.endswith(b"\xff\xd9")
        or len(data) > MAX_IMAGE
    ):
        raise ProviderError("invalid_frame", "Expected locally encoded JPEGs up to 2 MiB each.")
    # The trusted media sampler re-encodes from pixels. Reject metadata-bearing
    # APP1 (EXIF/XMP), APP13 (IPTC) or comment blocks as a second privacy barrier.
    cursor = 2
    while cursor + 3 < len(data) and data[cursor] == 255:
        marker = data[cursor + 1]
        if marker == 0xDA:
            break
        if marker in (0xE1, 0xED, 0xFE):
            raise ProviderError("invalid_frame", "Remove image metadata before analysis.")
        size = int.from_bytes(data[cursor + 2 : cursor + 4], "big")
        if size < 2:
            raise ProviderError("invalid_frame", "Invalid JPEG segment.")
        cursor += size + 2
    return data


@dataclass(frozen=True, slots=True)
class Frame:
    timestamp_ms: int
    jpeg: bytes | Path = field(repr=False)
    phash: str = ""
    reasons: tuple[str, ...] = ()
    frame_hash: str = ""

    def __post_init__(self) -> None:
        if type(self.timestamp_ms) is not int or not 0 <= self.timestamp_ms < MAX_DURATION_MS:
            raise ProviderError(
                "timestamp", "Frame timestamps must be nonnegative integer milliseconds."
            )
        if self.phash and not re.fullmatch(r"[a-fA-F0-9]{16}", self.phash):
            raise ProviderError("invalid_frame", "Expected a 64-bit perceptual hash.")
        b = _frame_data(self.jpeg)
        checksum = hashlib.sha256(b).hexdigest()
        if self.frame_hash and self.frame_hash != checksum:
            raise ProviderError("stale_frame", "Image changed; prepare a new plan.")
        object.__setattr__(self, "frame_hash", checksum)
        object.__setattr__(self, "reasons", tuple(self.reasons))

    def read(self) -> bytes:
        """Recheck disk-backed images immediately before preview or dispatch."""
        b = _frame_data(self.jpeg)
        if hashlib.sha256(b).hexdigest() != self.frame_hash:
            raise ProviderError("stale_frame", "Image changed; prepare a new plan.")
        return b

    def public(self) -> dict[str, Any]:
        return {
            "timestamp_ms": self.timestamp_ms,
            "frame_hash": self.frame_hash,
            "reasons": list(self.reasons),
        }


FrameLike = Frame | Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Window:
    start_ms: int
    end_ms: int
    frames: tuple[Frame, ...]
    context: Frame | None = None

    @property
    def inputs(self) -> tuple[Frame, ...]:
        return (self.context, *self.frames) if self.context else self.frames

    @property
    def interval(self) -> Range:
        return self.start_ms, self.end_ms


def merge_ranges(spans: Iterable[Range]) -> list[list[int]]:
    merged: list[list[int]] = []
    for a, b in sorted(spans):
        if a >= b:
            continue
        if merged and merged[-1][1] >= a:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return merged


def windows_for(frames: tuple[Frame, ...], included: Sequence[Range]) -> tuple[Window, ...]:
    """Each frame gets one score slot. A look-back frame helps classify transitions.

    Limit input to six images in any six-second span. A look-back never crosses an
    exclusion. Distinct disjoint windows have disjoint coverage even with context.
    """
    windows: list[Window] = []
    for start, end in included:
        rows = [f for f in frames if start <= f.timestamp_ms < end]
        pos = 0
        while pos < len(rows):
            first = rows[pos].timestamp_ms
            cursor = max(start, first - 250) if not pos else first
            context = (
                rows[pos - 1] if pos and first - rows[pos - 1].timestamp_ms <= MAX_STEP_MS else None
            )
            left = context.timestamp_ms if context else first
            stop = pos + 1
            while (
                stop < len(rows)
                and stop - pos < (5 if context else 6)
                and rows[stop].timestamp_ms - left < 6000
                and rows[stop].timestamp_ms - rows[stop - 1].timestamp_ms <= MAX_STEP_MS
            ):
                stop += 1
            # If the *next* heartbeat lies beyond the six-second boundary, move
            # the last frame into the next window, rather than truncating the
            # interval and creating a phantom unscanned gap in a continuous run.
            while True:
                upper = rows[stop].timestamp_ms if stop < len(rows) else end
                upper = min(upper, rows[stop - 1].timestamp_ms + MAX_STEP_MS)
                if upper - cursor <= 6000 or stop == pos + 1:
                    break
                stop -= 1
            windows.append(Window(cursor, upper, tuple(rows[pos:stop]), context))
            pos = stop
    return tuple(windows)


def _gaps(windows: tuple[Window, ...], spans: Sequence[Range]) -> list[Range]:
    gaps: list[Range] = []
    for start, end in spans:
        cursor = start
        for w in windows:
            if w.start_ms >= end or w.end_ms <= start:
                continue
            if w.start_ms > cursor:
                gaps.append((cursor, w.start_ms))
            cursor = max(cursor, w.end_ms)
        if cursor < end:
            gaps.append((cursor, end))
    return gaps


@dataclass(frozen=True, slots=True)
class Plan:
    task: str
    success: str
    source_sha256: str
    included: tuple[Range, ...]
    max_requests: int
    concurrency: int
    frames: tuple[Frame, ...]
    refine_frames: tuple[Frame, ...]
    windows: tuple[Window, ...]
    custom: tuple[tuple[str, str, float], ...]
    unscanned: tuple[Range, ...]
    refinement_reserve: int
    sampler_version: str
    plan_hash: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "plan_hash", self.fingerprint())

    @property
    def detectors(self) -> dict[str, str]:
        return {**BUILTINS, **{k: q for k, q, _ in self.custom}}

    @property
    def planned_requests(self) -> int:
        return len(self.windows)

    def fingerprint(self) -> str:
        return digest(
            {
                "model": MODEL,
                "adapter": ADAPTER_VERSION,
                "question_version": QUESTION_VERSION,
                "sampler": self.sampler_version,
                "resolution": RESOLUTION,
                "source": self.source_sha256,
                "task": self.task,
                "success": self.success,
                "included": self.included,
                "max_requests": self.max_requests,
                "concurrency": self.concurrency,
                "custom": self.custom,
                "builtins": dict(BUILTINS),
                "windows": [
                    (w.interval, [(f.timestamp_ms, f.frame_hash) for f in w.inputs])
                    for w in self.windows
                ],
                "refinements": [(f.timestamp_ms, f.frame_hash) for f in self.refine_frames],
            }
        )

    def public(self) -> dict[str, Any]:
        return {
            "plan_hash": self.plan_hash,
            "model": MODEL,
            "question_version": QUESTION_VERSION,
            "sampler_version": self.sampler_version,
            "adapter_version": ADAPTER_VERSION,
            "task": self.task,
            "success": self.success,
            "detectors": self.detectors,
            "thresholds": {k: t for k, _, t in self.custom},
            "frames": [f.public() for f in self.frames],
            "refinement_frames": [f.public() for f in self.refine_frames],
            "included": [list(r) for r in self.included],
            "max_requests": self.max_requests,
            "concurrency": self.concurrency,
            "planned_requests": self.planned_requests,
            "refinement_reserve": self.refinement_reserve,
            "unscanned": [list(r) for r in self.unscanned],
            "resolution": RESOLUTION,
            "disclosure": DISCLOSURE,
            "price": dict(PRICE),
            "terms": "https://aistudio.google.com/docs/terms",
        }


def _as_frames(data: Iterable[FrameLike], spans: Sequence[Range]) -> tuple[Frame, ...]:
    result: dict[int, Frame] = {}
    for i, value in enumerate(data):
        if i >= 7200:
            raise ProviderError("too_many_frames", "Trim the recording or reduce sampling density.")
        if isinstance(value, Frame):
            frame = value
        else:
            try:
                frame = Frame(
                    value["timestamp_ms"],
                    value["jpeg"],
                    value.get("phash", ""),
                    tuple(value.get("reasons", ())),
                    value.get("frame_hash", ""),
                )
            except (KeyError, TypeError):
                raise ProviderError("invalid_frame", "Missing frame bytes or timestamp.") from None
        ts = frame.timestamp_ms
        if not any(a <= ts < b for a, b in spans):
            continue
        if ts in result and frame.frame_hash != result[ts].frame_hash:
            raise ProviderError("timestamp", "Conflicting pictures share a timestamp.")
        result[ts] = frame
    return tuple(result[i] for i in sorted(result))


def make_plan(
    frames: Iterable[FrameLike],
    *,
    task: str,
    success: str,
    source_sha256: str,
    included: Sequence[Sequence[int]],
    max_requests: int = 60,
    detectors: Pack | None = None,
    refine_frames: Iterable[FrameLike] = (),
    concurrency: int = 2,
    sampler_version: str = SAMPLER_VERSION,
) -> Plan:
    """Bind the complete outbound scope, including potential refinements, before consent."""
    if type(max_requests) is not int or not 1 <= max_requests <= MAX_REQUESTS:
        raise ProviderError("budget", f"Set a request ceiling from 1 to {MAX_REQUESTS}.")
    if type(concurrency) is not int or concurrency not in (1, 2):
        raise ProviderError("budget", "Use either one or two in-flight requests.")
    if not isinstance(source_sha256, str) or not re.fullmatch("[a-f0-9]{64}", source_sha256):
        raise ProviderError("source", "Source must have a SHA-256 content hash.")
    if not included or len(included) > 256:
        raise ProviderError("invalid_ranges", "Choose at least one and at most 256 spans.")
    spans: list[Range] = []
    for r in included:
        if (
            len(r) != 2
            or any(type(n) is not int for n in r)
            or not 0 <= r[0] < r[1] <= MAX_DURATION_MS
            or (spans and r[0] < spans[-1][1])
        ):
            raise ProviderError("invalid_ranges", "Use sorted, non-overlapping source intervals.")
        spans.append((r[0], r[1]))
    validated = validate_detectors({} if detectors is None else detectors)
    custom = tuple((k, v["question"], v["threshold"]) for k, v in sorted(validated.items()))
    selected = _as_frames(frames, spans)
    if not selected:
        raise ProviderError("empty", "No selected frames in the included ranges.")
    times = {f.timestamp_ms for f in selected}
    candidates = tuple(f for f in _as_frames(refine_frames, spans) if f.timestamp_ms not in times)
    reserve = max(1, max_requests // 5) if candidates and max_requests > 1 else 0
    scheduled = windows_for(selected, spans)[: max_requests - reserve]
    base = tuple(f for w in scheduled for f in w.frames)
    gaps = tuple((a, b) for a, b in merge_ranges(_gaps(scheduled, spans)))
    refinement = tuple(
        f for f in candidates if reserve and not any(a <= f.timestamp_ms < b for a, b in gaps)
    )
    if sum(len(f.jpeg) for f in (*base, *refinement) if isinstance(f.jpeg, bytes)) > 192 * 2**20:
        raise ProviderError("too_many_frames", "Trim this selection or use disk-backed previews.")
    return Plan(
        clean_text(task, "task", 1000),
        clean_text(success, "success cue", 1000),
        source_sha256,
        tuple(spans),
        max_requests,
        concurrency,
        base,
        refinement,
        scheduled,
        custom,
        gaps,
        reserve,
        clean_text(sampler_version, "sampler version", 100),
    )
