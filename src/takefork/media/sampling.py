"""PTS-preserving local scene and small-region sampling.

FFmpeg emits the *same* selected frames as a BGR stream and a clock stream.
Only local JPEGs re-encoded from these pixels can enter a provider plan.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import threading
from collections import deque
from collections.abc import Iterator
from pathlib import Path
from statistics import median
from typing import Any

import cv2
import numpy as np

from .probe import (
    MediaError,
    _probe,
    decoder,
    dimensions,
    local_tool_env,
    run,
    source_file,
    validate_spans,
)

SAMPLER_VERSION = "adaptive-jpeg-v1"
MEMORY_LIMIT = 192 * 1024**2
DISK_LIMIT = 1024**3
_FRAME = re.compile(rb"frame:(\d+)\s+pts:\s*(\d+)\s+pts_time:")
_FAILURE = "Cannot decode selected frames. Try a shorter H.264 MP4 or VP9 WebM."
Frame = dict[str, Any]


def _any_of(expressions: list[str]) -> str:
    # Long left-associative sums hit libavutil's expression-depth limit near
    # 100 terms. Group the 128 permitted ranges without expanding the filter.
    return "+".join(
        "(" + "+".join(expressions[i : i + 16]) + ")" for i in range(0, len(expressions), 16)
    )


def _frames(
    path: Path, info: dict[str, Any], spans: list[tuple[int, int]], *, max_width: int, period: int
) -> Iterator[tuple[int, np.ndarray]]:
    w, h = dimensions(info, max_width)
    # Select the first *real* PTS of each sampling bucket and span, including
    # narrow non-grid trim starts. No fps filter: it would duplicate stale images.
    keep = _any_of([f"between(pts,{a},{b - 1})" for a, b in spans])
    every = _any_of(
        [
            "isnan(prev_selected_pts)",
            f"gt(floor(pts/{period}),floor(prev_selected_pts/{period}))",
            *(f"(lt(prev_pts,{a})*gte(pts,{a}))" for a, _ in spans if a),
        ]
    )
    vf = (
        f"setpts=PTS-STARTPTS,settb=1/1000,select='({keep})*({every})',"
        f"scale={w}:{h}:flags=fast_bilinear,format=bgr24,"
        "metadata=mode=add:key=takefork.time:value=1,"
        r"metadata=mode=print:key=takefork.time:file='pipe\:2':direct=1"
    )
    args = decoder(path, info)
    args[args.index("error")] = "quiet"  # pipe 2 carries *only* the paired PTS records
    args += [
        "-vf",
        vf,
        "-threads",
        "1",
        "-fps_mode",
        "passthrough",
        "-c:v",
        "rawvideo",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    try:
        process = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=local_tool_env(),
        )
    except OSError:
        raise MediaError("Cannot start FFmpeg. Install it and check PATH.") from None
    timer = threading.Timer(max(30, 20 + info["duration_ms"] / 1000 * 2), process.kill)
    timer.daemon = True
    timer.start()
    count = 0
    last = -1
    assert process.stderr is not None and process.stdout is not None
    try:
        while line := process.stderr.readline(256):
            match = _FRAME.match(line)
            if (
                match is None
                or int(match[1]) != count
                or process.stderr.readline(64).strip() != b"takefork.time=1"
            ):
                raise MediaError(_FAILURE)
            count += 1
            if count > 1 + info["duration_ms"] // period + len(spans):
                raise MediaError("Too many decoded frames. Trim to a shorter region.")
            pts = int(match[2])
            raw = process.stdout.read(w * h * 3)
            if len(raw) != w * h * 3 or pts <= last or not any(a <= pts < b for a, b in spans):
                raise MediaError(_FAILURE)
            last = pts
            yield pts, np.frombuffer(raw, dtype=np.uint8).reshape(h, w, 3)
        if process.wait() != 0 or count == 0:
            raise MediaError(_FAILURE)
    finally:
        timer.cancel()
        if process.poll() is None:
            process.kill()
        process.wait()
        process.stdout.close()
        process.stderr.close()


def _jpeg(image: np.ndarray) -> bytes:
    try:
        ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 88])
    except cv2.error:
        raise MediaError("Cannot prepare a preview image.") from None
    if not ok:
        raise MediaError("Cannot encode a preview image.")
    return buf.tobytes()


def preview(path: str | Path, timestamp_ms: int = 0, *, max_width: int = 480) -> bytes:
    """Return a local square-pixel JPEG at or immediately after the timestamp."""
    source = source_file(path)
    info = _probe(source)
    validate_spans([[timestamp_ms, info["duration_ms"]]], info["duration_ms"])
    w, h = dimensions(info, max_width)
    raw = run(
        decoder(source, info)
        + [
            "-vf",
            (
                f"setpts=PTS-STARTPTS,trim=start={timestamp_ms / 1000:.3f},"
                f"scale={w}:{h}:flags=bicubic,format=bgr24"
            ),
            "-frames:v",
            "1",
            "-c:v",
            "rawvideo",
            "-threads",
            "1",
            "-f",
            "rawvideo",
            "pipe:1",
        ],
        timeout=30 + timestamp_ms / 1000,
        message=_FAILURE,
    )
    if len(raw) != w * h * 3:
        raise MediaError("No decoded frame at that timestamp. Select an earlier moment.")
    return _jpeg(np.frombuffer(raw, dtype=np.uint8).reshape(h, w, 3))


def _visual(image: np.ndarray) -> tuple[np.ndarray, int]:
    gray = cv2.cvtColor(
        cv2.resize(image, (256, 144), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY
    )
    tiny = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    dhash = int.from_bytes(np.packbits(tiny[:, 1:] > tiny[:, :-1]).tobytes(), "big")
    return gray, dhash


class _Classifier:
    """Rolling baseline per included span. Only two gray planes are retained."""

    def __init__(self) -> None:
        self.levels: deque[float] = deque(maxlen=12)
        self.peaks: deque[float] = deque(maxlen=12)
        self.last_change: int | None = None
        self.last_hold: int | None = None
        self.last: tuple[Frame, np.ndarray] | None = None
        self.representative: tuple[Frame, np.ndarray] | None = None

    def add(self, row: Frame, gray: np.ndarray) -> None:
        tick = row["timestamp_ms"]
        if not self.last or not self.representative:
            row["reasons"].append("span-start")
            self.last = self.representative = row, gray
            return
        before, previous = self.last
        anchor, retained = self.representative
        diff = cv2.absdiff(gray, previous)
        magnitude = float(diff.mean())
        peak = float(diff.reshape(9, 16, 16, 16).mean(axis=(1, 3)).max())
        count = int(np.count_nonzero(diff >= 18))
        distance = (int(row["phash"], 16) ^ int(before["phash"], 16)).bit_count()
        whole = magnitude >= max(0.75, 2.5 * (median(self.levels) if self.levels else 0))
        local = peak >= max(19, 1.9 * (median(self.peaks) if self.peaks else 0)) and count >= 95
        tiny = distance <= 2 and count < 85  # cursor-only displacement
        if tick - anchor["timestamp_ms"] > 2000 and before is not anchor:
            before["reasons"].append("periodic")
            self.representative = anchor, retained = before, previous
        new_event = self.last_change is None or tick - self.last_change >= 500 or magnitude >= 3
        if (whole or local) and not tiny and new_event:
            # A recent, visually identical pre-state already represents the
            # before-side. Don't spend another image on a cursor change.
            duplicate = (
                tick - anchor["timestamp_ms"] <= 1500
                and (int(before["phash"], 16) ^ int(anchor["phash"], 16)).bit_count() <= 2
                and np.count_nonzero(cv2.absdiff(previous, retained) >= 18) < 95
            )
            (anchor if duplicate else before)["reasons"].append("before-change")
            row["reasons"].append("global-change" if whole else "tile-change")
            self.last_change = tick
            self.last_hold = tick if magnitude >= 3 else None
        if self.last_hold is not None and tick - self.last_hold >= 750:
            row["reasons"].append("readable-hold")
            self.last_hold = None
        if not row["reasons"] and tick - anchor["timestamp_ms"] >= 2000:
            row["reasons"].append("periodic")
        if row["reasons"]:
            self.representative = row, gray
        self.levels.append(magnitude)
        self.peaks.append(peak)
        self.last = row, gray


def _sample(
    path: str | Path,
    included: list | None,
    *,
    mode: str,
    max_width: int,
    temp_dir: str | Path | None,
    refinements: bool,
) -> tuple[list[Frame], list[Frame]]:
    if mode not in ("adaptive", "dense", "uniform"):
        raise MediaError("Choose adaptive, dense or uniform sampling.")
    src = source_file(path)
    info = _probe(src)
    spans = validate_spans(included, info["duration_ms"])
    dest = Path(temp_dir) if temp_dir is not None else None
    if dest is not None:
        if dest.is_symlink():
            raise MediaError("Choose a private frame directory.")
        dest.mkdir(parents=True, exist_ok=True)
        cap = min(DISK_LIMIT, shutil.disk_usage(dest).free - 8 * 1024**2)
    else:
        cap = MEMORY_LIMIT
    current = 0
    total = 0
    rows: list[Frame] = []
    classifier = _Classifier()
    selected: list[Frame] = []
    candidates: list[Frame] = []

    def finish() -> None:
        for row in rows:
            if row["reasons"]:
                selected.append(row)
            elif refinements:
                row["reasons"].append("refinement-candidate")
                candidates.append(row)
        rows.clear()

    try:
        for tick, image in _frames(
            src, info, spans, max_width=max_width, period=1000 if mode == "uniform" else 250
        ):
            while tick >= spans[current][1]:
                finish()
                classifier = _Classifier()
                current += 1
            gray, dh = _visual(image)
            data = _jpeg(image)
            sha = hashlib.sha256(data).hexdigest()
            total += len(data)
            if total > cap:
                raise MediaError("Frame budget exceeded. Trim the selection or free local storage.")
            payload: Path | bytes = data
            if dest is not None:
                payload = dest / f"{sha}.jpg"
                try:
                    with payload.open("xb") as fp:
                        fp.write(data)
                except FileExistsError:
                    if (
                        payload.is_symlink()
                        or payload.stat().st_size != len(data)
                        or payload.read_bytes() != data
                    ):
                        raise MediaError("Frame storage changed. Regenerate the plan.") from None
            rows.append(
                {
                    "timestamp_ms": tick,
                    "jpeg": payload,
                    "frame_hash": sha,
                    "phash": f"{dh:016x}",
                    "reasons": [] if mode == "adaptive" else [mode],
                }
            )
            if mode == "adaptive":
                classifier.add(rows[-1], gray)
        finish()
    except OSError:
        raise MediaError("Frame preparation failed. Check storage and local permissions.") from None
    return selected, candidates


def sample_plan(
    path: str | Path,
    included: list | None = None,
    *,
    max_width: int = 960,
    temp_dir: str | Path | None = None,
) -> tuple[list[Frame], list[Frame]]:
    """Return selected and optional dense candidates. The caller owns temp_dir."""
    return _sample(
        path, included, mode="adaptive", max_width=max_width, temp_dir=temp_dir, refinements=True
    )


def sample_frames(
    path: str | Path,
    included: list | None = None,
    *,
    mode: str = "adaptive",
    max_width: int = 960,
    temp_dir: str | Path | None = None,
) -> list[Frame]:
    """Select adaptive, one-Hz or four-Hz samples without provider calls."""
    return _sample(
        path, included, mode=mode, max_width=max_width, temp_dir=temp_dir, refinements=False
    )[0]
