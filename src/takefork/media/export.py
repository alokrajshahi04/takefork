"""Silent, frame-boundary MP4 rendering and privacy-scoped evidence bundles."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any

from .probe import (
    MAX_SIZE,
    MediaError,
    _probe,
    decoder,
    dimensions,
    file_sha256,
    run,
    source_file,
    validate_spans,
)

Pathish = str | os.PathLike[str]
_FILENAME = re.compile(r"(?:demo|evidence/attempt-[a-zA-Z0-9_-]{1,64})\.mp4")
_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")
_EDIT_KINDS = {
    "add",
    "ignore",
    "merge",
    "move_anchor",
    "needs_review",
    "pair",
    "save_as_evidence",
    "split",
    "trim",
    "undo",
    "unpair",
    "use_for_demo",
}


def _space(folder: Path, count: int) -> None:
    if shutil.disk_usage(folder).free < count + 8 * 1024**2:
        raise MediaError(
            "Not enough free space. Choose another output folder or trim the recording."
        )


def _publish(staged: Path, target: Path) -> None:
    """Atomically publish a new file only. A race must never replace the original."""
    if target.parent.is_symlink():
        raise MediaError("Choose a destination without symlinked output folders.")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        if os.name == "nt":
            # Windows os.rename refuses to replace an existing file.
            os.rename(staged, target)
        else:
            os.link(staged, target)
    except FileExistsError:
        raise MediaError("An output file already exists. Choose a new destination.") from None
    except OSError:
        raise MediaError("Cannot save here. Choose a writable local filesystem.") from None


def _encode(
    source: Path, dest: Path, info: dict[str, Any], start: int, end: int, max_width: int | None
) -> dict[str, Any]:
    validate_spans([[start, end]], info["duration_ms"])
    w, h = dimensions(info, max_width)
    seconds = (end - start) / 1000
    _space(
        dest.parent,
        max(64 * 1024, round(info["size_bytes"] * seconds * 1000 / info["duration_ms"])),
    )
    # Output-side seek (after -i) decodes up to the desired presentation
    # timestamp. No keyframe copy and no frame-index/FPS arithmetic.
    origin = Fraction(info["time_base"]) * info["start_pts"]
    args = decoder(source, info)
    args[1:1] = ["-copyts"]
    limit = min(MAX_SIZE, max(0, shutil.disk_usage(dest.parent).free - 8 * 1024**2))
    args += [
        "-ss",
        f"{float(origin) + start / 1000:.9f}",
        "-t",
        f"{seconds:.3f}",
        "-vf",
        f"scale={w}:{h}:flags=bicubic,setsar=1,format=yuv420p",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "veryfast",
        "-crf",
        "19" if max_width is None else "23",
        "-fps_mode",
        "passthrough",
        "-enc_time_base",
        "1:10000",
        "-video_track_timescale",
        "10000",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        "-fs",
        str(limit),
        "-n",
        str(dest),
    ]
    run(
        args,
        timeout=max(45, 15 + (end / 1000) * 3),
        message=("Render failed. Check disk space, local recording and FFmpeg's libx264 encoder."),
    )
    result = _probe(dest, digest=True)
    tolerance = max(50, round(1000 / (info["fps"] or 20)))
    if (
        result["has_audio"]
        or result["codec"] != "h264"
        or abs(result["duration_ms"] - (end - start)) > tolerance
        or abs(result["start_pts"] * Fraction(result["time_base"]) * 1000) > tolerance
        or result["rotation"] != 0
    ):
        raise MediaError(
            "Rendered timestamps failed verification. Adjust the range or convert locally."
        )
    return {
        key: result[key]
        for key in ("sha256", "duration_ms", "width", "height", "size_bytes", "has_audio", "codec")
    }


def _single(
    path: Pathish, dest: Pathish, start_ms: int, end_ms: int | None, max_width: int | None
) -> dict[str, Any]:
    src = source_file(path)
    target = Path(dest).absolute()
    if target.exists() or target.is_symlink():
        raise MediaError("An output file already exists. Choose a new destination.")
    info = _probe(src)
    try:
        target.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(prefix=".takefork-", dir=target.parent) as tmp:
            staged = Path(tmp) / "clip.mp4"
            result = _encode(
                src,
                staged,
                info,
                start_ms,
                info["duration_ms"] if end_ms is None else end_ms,
                max_width,
            )
            _publish(staged, target)
            return result
    except OSError:
        raise MediaError(
            "Cannot write the clip. Check output permissions and free space."
        ) from None


def render_clip(path: Pathish, dest: Pathish, start_ms: int, end_ms: int) -> dict[str, Any]:
    """Re-encode one [start_ms, end_ms) range from the original, never a proxy."""
    return _single(path, dest, start_ms, end_ms, None)


def make_proxy(path: Pathish, dest: Pathish, *, max_width: int = 1280) -> dict[str, Any]:
    """Make a silent browser-compatible local preview without source metadata."""
    return _single(path, dest, 0, None, max_width)


def _clock(value: int | None) -> str:
    if value is None:
        return "not established"
    return f"{value // 60000:02d}:{value % 60000 // 1000:02d}.{value % 1000:03d}"


def _safe_text(text: Any) -> str:
    # Do not publish free-form prompts that look sensitive. Avoid interpreting
    # links, tables, HTML or newlines as Markdown, even after explicit opt-in.
    if not isinstance(text, str) or not text:
        return "Not included"
    if re.search(
        r"@|[/\\]|(?:api[_ -]?key|token|password|secret)\b|[\w-]{28,}", text, re.IGNORECASE
    ):
        return "Withheld for privacy"
    return re.sub(r"([\\`*_{}\[\]()#+.!|>~<-])", r"\\\1", " ".join(text.split())[:500])


def _report(manifest: dict[str, Any], review: dict[str, Any]) -> str:
    show_text = manifest["origin"] == "sample_hand_labeled" or review.get("share_text") is True
    task = _safe_text(review.get("task")) if show_text else "Withheld for privacy"
    goal = _safe_text(review.get("success")) if show_text else "Withheld for privacy"
    lines = [
        "# TakeFork · visual evidence",
        "",
        f"**Task:** {task}",
        "",
        f"**Expected result:** {goal}",
        "",
        f"**Origin:** `{manifest['origin']}` · silent clips · source times are local to the recording.",
        "",
        "**Cause unknown.** Only visible outcomes are reported.",
        "",
        "## Attempts",
        "",
    ]
    labels = {
        "error": "Visible failure",
        "success": "Visible confirmation",
        "unknown": "Needs review",
    }
    for attempt in manifest["attempts"]:
        marker = "Estimated action" if attempt.get("marker_source") == "estimated" else "Action"
        lines.extend(
            [
                f"### Attempt `{attempt['id']}` · {labels[attempt['outcome']]}",
                "",
                f"- Source: [{_clock(attempt['start_ms'])}, {_clock(attempt['end_ms'])})",
                f"- {marker}: {_clock(attempt.get('anchor_ms'))}",
                f"- First observed outcome: {_clock(attempt.get('outcome_ms'))}",
            ]
        )
        uncertainty = attempt.get("uncertainty_ms")
        if uncertainty:
            lines.append(f"- Uncertainty: {_clock(uncertainty[0])} to {_clock(uncertainty[1])}")
        else:
            lines.append("- Uncertainty: no finer interval supplied")
        if attempt.get("decision"):
            lines.append(f"- Manual review: `{attempt['decision']}`")
        lines.append("")
    pair = manifest.get("pair")
    if pair and pair.get("offset_ms") is not None:
        lines.extend(
            [
                (
                    f"**Comparison:** `{pair['left']}` and `{pair['right']}`, "
                    f"first observed difference at action {pair['offset_ms'] / 1000:+.3f} s."
                ),
                "",
            ]
        )
    lines.append(
        f"**Corrections:** {manifest['edit_count']} recorded (revision {manifest['revision']})."
    )
    if manifest.get("edits"):
        lines.append("")
        for edit in manifest["edits"]:
            target = f" on `{edit['id']}`" if "id" in edit else ""
            lines.append(f"- `{edit['op']}`{target}")
    lines += ["", "## Local files", ""]
    for clip in manifest["outputs"]:
        start, end = clip["range_ms"]
        lines.append(
            f"- [`{clip['file']}`]({clip['file']}) · source `{clip['source']}` "
            f"[{_clock(start)}, {_clock(end)})"
        )
    lines.extend(["- [Portable manifest](manifest.json)", ""])
    return "\n".join(lines)


def _edit_summary(edit: dict[str, Any], attempts: set[str]) -> dict[str, Any]:
    """Keep the correction trail, excluding notes, account IDs and snapshots."""
    op = edit.get("op")
    result = {"op": op if op in _EDIT_KINDS else "manual"}
    command = edit.get("command", {})
    for key in ("id", "left", "right", "new_id"):
        if command.get(key) in attempts:
            result[key] = command[key]
    for key in ("start_ms", "end_ms", "anchor_ms", "at_ms"):
        if type(command.get(key)) is int:
            result[key] = command[key]
    return result


def _portable(review: dict[str, Any], info: dict[str, Any]) -> dict[str, Any]:
    # Whitelist fields rather than trying to blacklist all sensitive app state.
    attempts = []
    seen = set()
    origin = review.get("origin", "manual")
    if not isinstance(origin, str) or not _ID.fullmatch(origin):
        raise MediaError("Invalid review origin.")
    if review.get("duration_ms") != info["duration_ms"]:
        raise MediaError("Source duration changed. Relink the original before exporting.")
    included = validate_spans(review.get("included"), info["duration_ms"])
    for a in review["attempts"]:
        name = a["id"]
        if not _ID.fullmatch(name) or name in seen:
            raise MediaError("Invalid or duplicate attempt identifier.")
        seen.add(name)
        start, end = a["start_ms"], a["end_ms"]
        validate_spans([[start, end]], info["duration_ms"])
        if not any(lo <= start < end <= hi for lo, hi in included):
            raise MediaError("An attempt crosses an excluded range.")
        if a["outcome"] not in ("error", "success", "unknown"):
            raise MediaError("Invalid reviewed outcome.")
        for key in ("anchor_ms", "outcome_ms"):
            tick = a.get(key)
            if tick is not None and (type(tick) is not int or not start <= tick < end):
                raise MediaError("Attempt marker is outside its range.")
        clean = {
            key: a.get(key)
            for key in ("id", "start_ms", "end_ms", "anchor_ms", "outcome_ms", "outcome")
        }
        uncertainty = a.get("uncertainty_ms")
        if uncertainty and len(uncertainty) == 2 and all(type(t) is int for t in uncertainty):
            clean["uncertainty_ms"] = list(uncertainty)
        if a.get("decision") in ("use_for_demo", "save_as_evidence", "needs_review", "ignore"):
            clean["decision"] = a["decision"]
        if a.get("marker_source") in ("estimated", "sample", "manual"):
            clean["marker_source"] = a["marker_source"]
        attempts.append(clean)
    pair = review.get("pair")
    portable_pair = None
    if (
        pair
        and pair["left"] in seen
        and pair["right"] in seen
        and (type(pair.get("offset_ms")) is int or pair.get("offset_ms") is None)
    ):
        portable_pair = {key: pair.get(key) for key in ("left", "right", "offset_ms")}
    edits = review.get("edits", [])
    return {
        "schema_version": 1,
        "origin": origin,
        "revision": int(review.get("revision", 0)),
        "duration_ms": info["duration_ms"],
        "source_sha256": info["sha256"],
        "source_time_base": info["time_base"],
        "source_start_pts": info["start_pts"],
        **({"source_rotation": info["rotation"]} if info["rotation"] else {}),
        "attempts": attempts,
        "pair": portable_pair,
        "edit_count": len(edits),
        **({"edits": [_edit_summary(edit, seen) for edit in edits]} if edits else {}),
        "outputs": [],
        "render": {"codec": "h264", "pixel_format": "yuv420p", "audio": False, "crf": 19},
    }


def export_bundle(
    path: Pathish,
    out_dir: Pathish,
    review: dict[str, Any],
    *,
    demo: bool = True,
    evidence: bool = True,
    report: bool = True,
    evidence_approved: bool = False,
) -> dict[str, Any]:
    """Export approved clips, a manifest and optionally a deterministic local report.

    Every output is fully rendered, probed and checked before publication. An
    existing destination file is never replaced, even if a second export races.
    """
    src = source_file(path)
    dest = Path(out_dir).absolute()
    if dest.is_symlink() or (dest / "evidence").is_symlink():
        raise MediaError("Choose a destination without symlinked output folders.")
    info = _probe(src, digest=True)
    if review.get("source_sha256", info["sha256"]) != info["sha256"]:
        raise MediaError("Source changed. Relink the original before exporting.")
    try:
        manifest = _portable(review, info)
        attempts = {a["id"]: a for a in manifest["attempts"]}
        selected: dict[str, dict[str, Any]] = {}
        for output in review["outputs"]:
            name, ident = output["file"], output["source"]
            if not _FILENAME.fullmatch(name):
                raise MediaError("Invalid output filename.")
            is_demo = name == "demo.mp4"
            if not (demo if is_demo else evidence):
                continue
            if not is_demo and not evidence_approved:
                raise MediaError("Preview and explicitly approve the evidence before exporting.")
            if not is_demo and name != f"evidence/attempt-{ident}.mp4":
                raise MediaError("Evidence filename does not match the reviewed attempt.")
            attempt = attempts[ident]
            if name in selected or attempt.get("decision") in ("ignore", "needs_review"):
                raise MediaError("Duplicate or unresolved clip. Review the ranges first.")
            expected = "success" if is_demo else "error"
            approved = "use_for_demo" if is_demo else "save_as_evidence"
            if attempt.get("decision") != approved and (
                attempt["outcome"] != expected or attempt.get("decision") is not None
            ):
                raise MediaError("This clip has not been approved for the chosen output.")
            ((lo, hi),) = validate_spans([output["range_ms"]], info["duration_ms"])
            if not attempt["start_ms"] <= lo < hi <= attempt["end_ms"]:
                raise MediaError("An export would include a different attempt or excluded frames.")
            selected[name] = {"file": name, "source": ident, "range_ms": [lo, hi]}
        if not selected and (demo or evidence):
            raise MediaError("No matching reviewed ranges. Mark a take manually first.")
        if not selected and not report:
            raise MediaError("Select at least one output.")
        files = [*selected, *(["report.md"] if report else []), "manifest.json"]
        if any((dest / name).exists() or (dest / name).is_symlink() for name in files):
            raise MediaError("An output file already exists. Choose a new destination.")
        dest.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(prefix=".takefork-", dir=dest) as tmp:
            staging = Path(tmp)
            for name, clip in selected.items():
                local = staging / name
                local.parent.mkdir(exist_ok=True, parents=True)
                lo, hi = clip["range_ms"]
                result = _encode(src, local, info, lo, hi, None)
                manifest["outputs"].append({**clip, **result})
            if file_sha256(src) != info["sha256"]:
                raise MediaError("The source changed during export. Relink and try again.")
            if report:
                (staging / "report.md").write_text(
                    _report(manifest, review), encoding="utf-8", newline="\n"
                )
            (staging / "manifest.json").write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            created = []
            try:
                for name in files:
                    _publish(staging / name, dest / name)
                    created.append(name)
            except Exception:
                for name in created:
                    (dest / name).unlink(missing_ok=True)
                raise
        return manifest
    except MediaError:
        raise
    except (TypeError, ValueError, IndexError, KeyError, AttributeError):
        raise MediaError("Invalid review metadata. Check clip ranges and selections.") from None
    except OSError:
        raise MediaError(
            "Cannot write export. Check free space and destination permissions."
        ) from None
