"""Real-media contract tests. All input is staged or generated locally."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import cv2
import numpy as np
import pytest

from takefork.media import (
    MediaError,
    export_bundle,
    make_proxy,
    preview,
    probe,
    render_clip,
    sample_frames,
    sample_plan,
)

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "sample"
SOURCE = SAMPLE / "source.mp4"
pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg tools required"
)


def fixture() -> dict[str, Any]:
    return json.loads((SAMPLE / "manifest.json").read_text(encoding="utf-8"))


def ffmpeg(*args: str | Path) -> None:
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-threads", "1", *args], timeout=30, check=True
    )


def synth(
    path: Path, *, rate: int = 20, extra: tuple[str, ...] = (), codec: str = "libx264"
) -> None:
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=224x128:rate={rate}:duration=4",
        *extra,
        "-an",
        "-threads",
        "1",
        "-g",
        "600",
        "-c:v",
        codec,
        path,
    )


def gray(img: bytes) -> np.ndarray:
    pixels = cv2.imdecode(np.frombuffer(img, np.uint8), cv2.IMREAD_GRAYSCALE)
    assert pixels is not None
    return pixels


def test_sample_ranges_and_manifest(tmp_path: Path) -> None:
    """T01/T02: real pixels at both sides of each cut, no input mutation."""
    original = probe(SOURCE)
    assert original["duration_ms"] == 36000 and original["sha256"] == fixture()["source_sha256"]
    assert not original["has_audio"]
    folder = tmp_path / "export à"
    manifest = export_bundle(SOURCE, folder, fixture(), evidence_approved=True)
    assert json.loads((folder / "manifest.json").read_text()) == manifest
    assert manifest["pair"] == {"left": "a", "right": "b", "offset_ms": 2000}
    assert {a["anchor_ms"] + 2000 for a in manifest["attempts"]} == {10000, 28000}
    assert [out["duration_ms"] for out in manifest["outputs"]] == [14000, 10000]
    assert [out["range_ms"] for out in manifest["outputs"]] == [[18000, 32000], [3000, 13000]]
    for out in manifest["outputs"]:
        path = folder / out["file"]
        assert out["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        assert not out["has_audio"] and out["codec"] == "h264"
        ffmpeg("-xerror", "-i", path, "-f", "null", "-")
        start, end = out["range_ms"]
        for t in (0, end - start - 50):
            a, b = gray(preview(SOURCE, start + t)), gray(preview(path, t))
            assert cv2.absdiff(a, b).mean() < 2.5
    md = (folder / "report.md").read_text(encoding="utf-8")
    assert "(evidence/attempt-a.mp4)" in md and "Cause unknown." in md
    assert "00:08.000" in md and "00:28.000" in md and "+2.000" in md
    assert str(SAMPLE) not in md and str(tmp_path) not in md
    assert probe(SOURCE)["sha256"] == original["sha256"]
    with pytest.raises(MediaError, match="already exists"):
        export_bundle(SOURCE, folder, fixture(), evidence_approved=True)


def test_adaptive_sampling_is_not_replay(tmp_path: Path) -> None:
    """Real 4 Hz image probes, not hand labels; refinement stays opt-in."""
    selected, extra = sample_plan(SOURCE, temp_dir=tmp_path)
    times = [r["timestamp_ms"] for r in selected]
    assert {8000, 10000, 26000, 28000} <= set(times)
    assert times == sorted(set(times))
    assert max(np.diff(times)) <= 2000
    assert len(selected) < len(selected) + len(extra) == 144
    assert sorted(r["timestamp_ms"] for r in selected + extra) == list(range(0, 36000, 250))
    for frame in selected + extra:
        data = frame["jpeg"].read_bytes()
        assert frame["reasons"] and len(frame["phash"]) == 16
        assert hashlib.sha256(data).hexdigest() == frame["frame_hash"]
        assert data[:2] == b"\xff\xd8" and not any(
            marker in data for marker in (b"Exif", b"GPSInfo")
        )
    assert [r["timestamp_ms"] for r in sample_frames(SOURCE, mode="uniform")] == list(
        range(0, 36000, 1000)
    )


def test_masked_spans_and_corrupt_input(tmp_path: Path) -> None:
    spans = [[30, 75], [100, 155], [888, 955], [3935, 4000], [7700, 8200]]
    rows = sample_frames(SOURCE, spans, mode="dense")
    assert [r["timestamp_ms"] for r in rows] == [50, 100, 900, 3950, 7700, 7750, 8000]
    for frame in rows:
        assert any(a <= frame["timestamp_ms"] < b for a, b in spans)
    broken = tmp_path / "private user name.mp4"
    broken.write_bytes(b"not a valid video")
    with pytest.raises(MediaError, match="decode") as exc:
        probe(broken)
    assert broken.name not in str(exc.value) and str(tmp_path) not in str(exc.value)
    with pytest.raises(MediaError):
        probe("https://example.invalid/recording.mp4")
    with pytest.raises(MediaError):
        sample_plan(SOURCE, [[0, 350], [100, 32000]])


def test_vfr_and_nonzero_pts(tmp_path: Path) -> None:
    """T05: actual nonuniform timestamps, rotated source epoch, delayed first frame."""
    source = tmp_path / "नमस्ते takes with spaces.mp4"
    synth(
        source,
        rate=17,
        extra=(
            "-vf",
            "select='not(mod(n,3))+eq(mod(n,7),1)',setpts=PTS+2/TB",
            "-fps_mode",
            "passthrough",
        ),
    )
    raw = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "frame=best_effort_timestamp_time",
            "-select_streams",
            "v:0",
            "-of",
            "json",
            source,
        ],
        timeout=15,
    )
    ticks = sorted(float(f["best_effort_timestamp_time"]) for f in json.loads(raw)["frames"])
    assert len({round((a - b) * 1000) for a, b in zip(ticks[1:], ticks, strict=False)}) > 1
    assert ticks[0] == 2.0
    info = probe(source)
    expected = [round((t - ticks[0]) * 1000) for t in ticks]
    assert info["start_pts"] > 0 and info["time_base"]
    rows = sample_frames(source, mode="dense")
    assert all(r["timestamp_ms"] in expected for r in rows)
    assert any(r["timestamp_ms"] % 250 for r in rows)
    out = tmp_path / "可.mp4"
    clip = render_clip(source, out, 1050, 3150)
    assert abs(clip["duration_ms"] - 2100) <= max(50, round(1000 / info["fps"]))
    assert cv2.absdiff(gray(preview(source, 1050)), gray(preview(out))).mean() < 5


def test_rotated_portrait(tmp_path: Path) -> None:
    original, src = tmp_path / "landscape.mp4", tmp_path / "clockwise.mp4"
    synth(original)
    helptext = subprocess.check_output(["ffmpeg", "-hide_banner", "-h", "full"], timeout=10)
    if b"-display_rotation" in helptext:
        ffmpeg("-display_rotation:v:0", "90", "-i", original, "-c", "copy", src)
    else:
        ffmpeg("-i", original, "-c", "copy", "-metadata:s:v:0", "rotate=90", src)
    info = probe(src)
    assert info["rotation"] == 90 and (info["width"], info["height"]) == (128, 224)
    assert gray(preview(src)).shape == (224, 128)
    clip = tmp_path / "portrait.mp4"
    result = render_clip(src, clip, 1050, 2500)
    assert (result["width"], result["height"]) == (128, 224)
    assert probe(clip)["rotation"] == 0 and result["duration_ms"] == 1450


def test_webm_dual_stream_privacy_and_proxy(tmp_path: Path) -> None:
    """T05/T08: audio and private metadata never enter pixels or exports."""
    source = tmp_path / "unlisted filename.webm"
    sentinel = "test-private-information-62470"
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=200x100:rate=15:duration=2",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=24000:cl=mono",
        "-t",
        "2",
        "-threads",
        "1",
        "-c:v",
        "libvpx",
        "-c:a",
        "libopus",
        "-metadata",
        f"title={sentinel}",
        source,
    )
    info = probe(source)
    assert info["codec"] == "vp8" and info["container"] == "webm" and info["has_audio"]
    path = tmp_path / "proxy.mp4"
    proxy = make_proxy(source, path, max_width=160)
    assert not proxy["has_audio"] and proxy["codec"] == "h264"
    assert (proxy["width"], proxy["height"]) == (160, 80)
    assert sentinel.encode() not in path.read_bytes()
    for item in sample_frames(source):
        assert sentinel.encode() not in item["jpeg"]
    assert sentinel.encode() in source.read_bytes()


def test_report_redacts_unapproved_text_and_paths(tmp_path: Path) -> None:
    review = fixture()
    fake = "test-secret-API-PLANTED-01234567890123"
    review.update(
        origin="gemini",
        task=fake,
        success="someone@example.test",
        file=str(tmp_path),
        edits=[{"decision": "override", "private": fake}],
    )
    result = export_bundle(SOURCE, tmp_path, review, demo=False, evidence=False, report=True)
    report = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "Withheld for privacy" in report and result["edit_count"] == 1
    assert not result["outputs"]
    for sensitive in (fake, "example.test", str(tmp_path)):
        assert sensitive not in json.dumps(result) + report


def test_invalid_output_masks_and_approval(tmp_path: Path) -> None:
    with pytest.raises(MediaError, match="approve"):
        export_bundle(SOURCE, tmp_path, fixture())
    with pytest.raises(MediaError, match="excluded"):
        export_bundle(
            SOURCE,
            tmp_path,
            {**fixture(), "included": [[0, 12000], [18000, 32000]]},
            evidence_approved=True,
        )
    manifest = fixture()
    manifest["outputs"][0]["file"] = "../demo.mp4"
    with pytest.raises(MediaError, match="filename"):
        export_bundle(SOURCE, tmp_path, manifest, evidence_approved=True)
    with pytest.raises(MediaError, match="changed"):
        export_bundle(
            SOURCE, tmp_path, {**fixture(), "source_sha256": "0" * 64}, evidence_approved=True
        )
    assert list(tmp_path.iterdir()) == []


def test_unsupported_codec_and_low_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / "mjpeg.mp4"
    synth(src, codec="mjpeg")
    with pytest.raises(MediaError, match="codec"):
        probe(src)
    with pytest.raises(MediaError, match="already exists"):
        render_clip(SOURCE, SOURCE, 400, 600)
    monkeypatch.setattr(shutil, "disk_usage", lambda p: SimpleNamespace(free=1))
    with pytest.raises(MediaError, match="space"):
        render_clip(SOURCE, tmp_path / "no-room.mp4", 10, 10000)
    assert not (tmp_path / "no-room.mp4").exists()
    assert not list(tmp_path.glob(".takefork-*"))


def test_sparse_regions_keep_a_small_toast_but_drop_cursor_only_motion(tmp_path: Path) -> None:
    src = tmp_path / "toast.mp4"
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=c=black:size=512x288:rate=20:duration=5",
        "-vf",
        "drawbox=x=6:y=20:w=8:h=8:c=white:t=fill:enable='between(t,0.4,0.8)',"
        "drawbox=x=416:y=224:w=28:h=18:c=gray:t=fill:enable='between(t,1.2,1.8)'",
        "-an",
        "-c:v",
        "libx264",
        "-threads",
        "1",
        src,
    )
    selected, candidates = sample_plan(src)
    events = {row["timestamp_ms"]: row["reasons"] for row in selected}
    # The small gray rectangle covers less than 0.4% of the screen. Its
    # appearance and disappearance both matter, but the 8x8 cursor does not.
    assert "tile-change" in events[1250] and "tile-change" in events[2000]
    assert "before-change" in events[0]
    assert "periodic" in events[4000]
    assert 500 not in events and 500 in {row["timestamp_ms"] for row in candidates}


def test_full_128_span_mask_does_not_exceed_filter_depth() -> None:
    spans = [[i * 200, i * 200 + 100] for i in range(128)]
    rows = sample_frames(SOURCE, spans, mode="dense", max_width=120)
    ticks = {r["timestamp_ms"] for r in rows}
    assert all(start in ticks for start, _ in spans)
    assert all(any(start <= t < end for start, end in spans) for t in ticks)


def test_mediarecorder_style_webm_without_duration(tmp_path: Path) -> None:
    src = tmp_path / "browser capture.webm"
    synth(src, codec="libvpx", extra=("-live", "1"))
    fields = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            src,
        ],
        timeout=10,
    )
    assert "duration" not in json.loads(fields)["format"]
    assert probe(src)["duration_ms"] == 4000
    result = make_proxy(src, tmp_path / "preview.mp4")
    assert result["duration_ms"] == 4000


def test_export_edit_summary_omits_private_history(tmp_path: Path) -> None:
    review = fixture()
    secret = "test-private-correction-comment"
    review.update(
        revision=2,
        edits=[
            {
                "op": "trim",
                "command": {"id": "b", "start_ms": 18500, "end_ms": 32000, "note": secret},
                "note": secret,
                "actor": secret,
                "before": [{"private": secret}],
            },
            {"op": "undo", "undid": secret},
        ],
    )
    bundle = export_bundle(SOURCE, tmp_path, review, demo=False, evidence=False)
    assert bundle["edits"] == [
        {"op": "trim", "id": "b", "start_ms": 18500, "end_ms": 32000},
        {"op": "undo"},
    ]
    report = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "trim" in report and "undo" in report
    assert secret not in json.dumps(bundle) + report


def test_media_child_processes_never_inherit_provider_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-synthetic-gemini")
    monkeypatch.setenv("Google_Api_Key", "test-synthetic-google")
    monkeypatch.setenv("TAKEFORK_TEST_TOOL_ENV", "preserved")
    originals = subprocess.Popen
    calls: list[str] = []

    def inspect(args: list[str], **kwargs: Any) -> subprocess.Popen:
        env = kwargs.get("env")
        assert env is not None
        assert not ({"GEMINI_API_KEY", "GOOGLE_API_KEY"} & {name.upper() for name in env})
        assert env["TAKEFORK_TEST_TOOL_ENV"] == "preserved"
        assert env["PATH"] == os.environ["PATH"]
        calls.append(args[0])
        return originals(args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", inspect)
    assert probe(SOURCE)["duration_ms"] == 36000
    assert sample_frames(SOURCE, [[0, 100]], max_width=120)
    assert preview(SOURCE)
    assert make_proxy(SOURCE, tmp_path / "proxy.mp4", max_width=120)
    assert set(calls) == {"ffmpeg", "ffprobe"}
    assert os.environ["GEMINI_API_KEY"] == "test-synthetic-gemini"
    assert os.environ["Google_Api_Key"] == "test-synthetic-google"
