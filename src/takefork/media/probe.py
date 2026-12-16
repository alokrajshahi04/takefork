"""Read a local MP4/WebM without giving FFmpeg a network-capable input."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

MAX_SIZE = 2 * 1024**3
MAX_DURATION = 900_000
MAX_DIMENSIONS = (3840, 2160)
FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm"
CODECS = {"h264", "hevc", "vp8", "vp9", "av1", "mpeg4"}
INPUT_OPTIONS = [
    "-max_alloc",
    "268435456",
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    FORMATS,
    "-probesize",
    "5000000",
    "-analyzeduration",
    "5000000",
    "-max_pixels",
    "8519680",
    "-threads",
    "2",
]


class MediaError(ValueError):
    """Safe to display to a local user; avoid embedding paths or stderr."""


def source_file(path: str | os.PathLike[str]) -> Path:
    try:
        candidate = Path(path).resolve(strict=True)
        if not candidate.is_file():
            raise MediaError("Select a regular local recording.")
        size = candidate.stat().st_size
        if size > MAX_SIZE:
            raise MediaError("Recording exceeds 2 GiB. Trim or compress it locally first.")
        if size == 0:
            raise MediaError("Recording is empty. Select a complete MP4 or WebM.")
        return candidate
    except (OSError, RuntimeError):
        raise MediaError("Cannot open recording. Relink the original local file.") from None


def file_sha256(path: Path) -> str:
    try:
        with path.open("rb") as fp:
            return hashlib.file_digest(fp, "sha256").hexdigest()
    except OSError:
        raise MediaError("Recording is no longer readable. Relink it first.") from None


def local_tool_env() -> dict[str, str]:
    """Keep normal tool configuration, never provider credentials."""
    return {
        name: value
        for name, value in os.environ.items()
        if name.upper() not in ("GEMINI_API_KEY", "GOOGLE_API_KEY")
    }


def run(args: list[str], *, timeout: float, message: str) -> bytes:
    try:
        result = subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=local_tool_env(),
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        raise MediaError("Install FFmpeg and ffprobe and put them on PATH.") from None
    except subprocess.TimeoutExpired:
        raise MediaError("Video processing timed out. Try a shorter local recording.") from None
    except OSError:
        raise MediaError("Cannot start media tools. Check your FFmpeg installation.") from None
    if result.returncode != 0:
        raise MediaError(message)
    return result.stdout


def _fraction(raw: Any, default: Fraction = Fraction(0)) -> Fraction:
    try:
        return Fraction(str(raw).replace(":", "/"))
    except (ValueError, ZeroDivisionError):
        return default


def _packet_span(path: Path, start_pts: int, time_base: Fraction) -> Fraction:
    """Find the end of a MediaRecorder WebM with no declared duration.

    Read two numeric columns, not frames or side data. Bound the output and
    reject truncation instead of returning an artificially short recording.
    """
    message = "Recording has no usable duration. Remux it locally first."
    raw = run(
        [
            "ffprobe",
            "-v",
            "error",
            *INPUT_OPTIONS,
            "-select_streams",
            "V:0",
            "-read_intervals",
            f"%+#{MAX_DURATION + 1}",
            "-show_entries",
            "packet=pts,duration:packet_side_data=",
            "-of",
            "csv=p=0",
            str(path),
        ],
        timeout=45,
        message=message,
    )
    previous: int | None = None
    latest: int | None = None
    length = 0
    for count, line in enumerate(io.BytesIO(raw), 1):
        if count > MAX_DURATION:
            raise MediaError("Too many video packets. Trim or remux locally.")
        fields = line.strip().split(b",")
        if len(fields) < 2 or fields[0] == b"N/A":
            continue
        stamp = int(fields[0])
        if latest is None or stamp > latest:
            previous, latest = latest, stamp
            length = 0 if fields[1] == b"N/A" else int(fields[1])
        elif stamp < latest and (previous is None or stamp > previous):
            previous = stamp
    if latest is None:
        raise MediaError(message)
    if length <= 0:
        if previous is None:
            raise MediaError(message)
        # MediaRecorder can omit packet durations too. Only the final frame's
        # hold is inferred, using the adjacent PTS, never a nominal rate.
        length = latest - previous
    return (latest + length - start_pts) * time_base


def _probe(path: Path, *, digest: bool = False) -> dict[str, Any]:
    """Read stream information and validate the first *decoded* display frame.

    First packet DTS need not equal first displayed PTS (notably with B frames).
    Probe a bounded prefix; never infer PTS from a nominal frame rate.
    """
    failure = "Cannot decode this recording. Convert it locally to H.264 MP4 or VP9 WebM."
    raw = run(
        [
            "ffprobe",
            "-v",
            "error",
            *INPUT_OPTIONS,
            "-read_intervals",
            "%+#32",
            "-show_entries",
            (
                "stream=index,codec_name,codec_type,width,height,sample_aspect_ratio,time_base,"
                "start_pts,start_time,duration,duration_ts,avg_frame_rate,r_frame_rate:"
                "stream_disposition=attached_pic:stream_side_data=rotation:stream_tags=rotate:"
                "frame=stream_index,best_effort_timestamp,width,height:format=format_name,duration,start_time"
            ),
            "-of",
            "json",
            str(path),
        ],
        timeout=25,
        message=failure,
    )
    try:
        meta = json.loads(raw)
        streams = meta["streams"]
        primary = next(
            s
            for s in streams
            if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
        )
        stream_id = int(primary["index"])
        codec = primary["codec_name"]
        if codec not in CODECS:
            raise MediaError("Unsupported video codec. Convert locally to H.264 MP4 or VP9 WebM.")
        parsed_width, parsed_height = int(primary["width"]), int(primary["height"])
        long, short = sorted((parsed_width, parsed_height), reverse=True)
        if short <= 0 or long > MAX_DIMENSIONS[0] or short > MAX_DIMENSIONS[1]:
            raise MediaError("Maximum resolution is 3840 × 2160 or 2160 × 3840. Resize locally.")
        rotation = (
            int(
                next(
                    (
                        item["rotation"]
                        for item in primary.get("side_data_list", [])
                        if "rotation" in item
                    ),
                    primary.get("tags", {}).get("rotate", 0),
                )
            )
            % 360
        )
        if rotation not in (0, 90, 180, 270):
            raise MediaError("Unsupported rotation. Rotate this clip locally to a right angle.")
        sar = _fraction(primary.get("sample_aspect_ratio"), Fraction(1))
        if not 0 < sar <= 16:
            raise MediaError("Invalid sample aspect ratio. Convert to a square-pixel video.")
        width, height = parsed_width, parsed_height
        if rotation in (90, 270):
            width, height, sar = height, width, 1 / sar
        if not (1 / 32 <= width * sar / height <= 32):
            raise MediaError("Unsupported display aspect ratio. Convert to square pixels.")
        time_base = _fraction(primary.get("time_base"))
        if time_base <= 0:
            raise MediaError("Recording has no usable time base.")
        # An audio-heavy file may have no video frame within the first 32 packets.
        first = next(
            (frame for frame in meta.get("frames", []) if frame["stream_index"] == stream_id), None
        )
        if first is None:
            extra = run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    *INPUT_OPTIONS,
                    "-select_streams",
                    "V:0",
                    "-read_intervals",
                    "%+#16",
                    "-show_entries",
                    "frame=best_effort_timestamp,width,height",
                    "-of",
                    "json",
                    str(path),
                ],
                timeout=25,
                message=failure,
            )
            first = json.loads(extra)["frames"][0]
        if not first.get("width") or not first.get("height"):
            raise MediaError(failure)
        start_pts = int(first.get("best_effort_timestamp", primary.get("start_pts", 0)))
        if primary.get("duration_ts") is not None:
            duration = int(primary["duration_ts"]) * time_base
        elif "duration" in primary:
            duration = _fraction(primary["duration"])
        elif "duration" in meta["format"]:
            # Matroska format duration includes a non-zero stream start.
            duration = _fraction(meta["format"]["duration"]) - max(
                start_pts * time_base, Fraction(0)
            )
        else:
            duration = _packet_span(path, start_pts, time_base)
        duration_ms = round(duration * 1000)
        if duration_ms <= 0:
            raise MediaError("Recording has no usable duration. Remux it locally first.")
        if duration_ms > MAX_DURATION:
            raise MediaError("Recording exceeds 15 minutes. Trim it locally first.")
        fps = _fraction(primary.get("avg_frame_rate")) or _fraction(primary.get("r_frame_rate"))
        if fps < 0 or fps > 1000:
            fps = Fraction(0)
        result: dict[str, Any] = {
            "duration_ms": duration_ms,
            "width": width,
            "height": height,
            "source_width": parsed_width,
            "source_height": parsed_height,
            "rotation": rotation,
            "sample_aspect_ratio": str(sar),
            "fps": float(fps) if fps else None,
            "codec": codec,
            "container": "webm" if "matroska" in meta["format"]["format_name"] else "mp4",
            "has_audio": any(s.get("codec_type") == "audio" for s in streams),
            "time_base": str(time_base),
            "start_pts": start_pts,
            "stream_index": stream_id,
            "size_bytes": path.stat().st_size,
            "available_bytes": shutil.disk_usage(path.parent).free,
        }
    except MediaError:
        raise
    except (TypeError, ValueError, KeyError, IndexError, OSError, StopIteration, OverflowError):
        raise MediaError(failure) from None
    if digest:
        result["sha256"] = file_sha256(path)
    return result


def probe(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Return safe JSON metadata, display dimensions, source hash and PTS origin."""
    return _probe(source_file(path), digest=True)


def dimensions(info: dict[str, Any], max_width: int | None) -> tuple[int, int]:
    """Calculate square-pixel dimensions after FFmpeg's automatic rotation."""
    if max_width is not None and (type(max_width) is not int or not 2 <= max_width <= 3840):
        raise MediaError("Image limit must be an integer from 2 to 3840.")
    width = info["width"] * float(_fraction(info["sample_aspect_ratio"], Fraction(1)))
    height = info["height"]
    ratio = min(1.0, (max_width or 3840) / max(width, height), 2160 / min(width, height))
    return max(2, 2 * round(width * ratio / 2)), max(2, 2 * round(height * ratio / 2))


def decoder(path: Path, info: dict[str, Any], *, verbose: bool = False) -> list[str]:
    return [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-v",
        "info" if verbose else "error",
        "-xerror",
        "-filter_threads",
        "2",
        *INPUT_OPTIONS,
        "-i",
        str(path),
        "-map",
        f"0:{info['stream_index']}",
        "-an",
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
    ]


def validate_spans(included: Any, duration_ms: int) -> list[tuple[int, int]]:
    if included is None:
        return [(0, duration_ms)]
    if not isinstance(included, (list, tuple)) or not included or len(included) > 128:
        raise MediaError("Choose between 1 and 128 included ranges.")
    spans: list[tuple[int, int]] = []
    for interval in included:
        if not isinstance(interval, (list, tuple)) or len(interval) != 2:
            raise MediaError("Expected a pair of millisecond timestamps.")
        a, b = interval
        if type(a) is not int or type(b) is not int or not (0 <= a < b <= duration_ms):
            raise MediaError("Selected range is outside the recording.")
        if spans and a < spans[-1][1]:
            raise MediaError("Included ranges must be sorted and non-overlapping.")
        spans.append((a, b))
    return spans
