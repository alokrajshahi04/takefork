"""Re-record the staged sample from real Chromium form interactions and visible UI states.

Developer-only. See docs/sample-provenance.md. No model or network calls.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import subprocess
import tempfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
FPS = 20
STEP = 1000 // FPS
WIDTH, HEIGHT = 960, 540
EMAIL = "demo@example.test"


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def position(t):
    """Deterministic pointer track. Move to input, submit, then reset."""
    marks = [
        (0, 58, 83),
        (900, 58, 83),
        (1850, 300, 385),
        (5300, 300, 385),
        (7210, 689, 386),
        (8750, 689, 386),
        (9680, 825, 404),
        (12000, 825, 404),
        (13650, 480, 409),
        (14100, 480, 409),
        (15700, 58, 83),
        (18000, 58, 83),
    ]
    for (a, x, y), (b, u, v) in itertools.pairwise(marks):
        if a <= t <= b:
            f = (t - a) / (b - a)
            f = f * f * (3 - 2 * f)
            return round(x + f * (u - x)), round(y + f * (v - y))
    raise ValueError(t)


def capture(path):
    events, frames = [], []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.environ.get("CHROMIUM_EXECUTABLE"), headless=True
        )
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, offline=True)
        page.clock.install(time=1700000000)
        page.clock.pause_at(1700000002)
        page.goto((HERE / "mock-waitlist/index.html").as_uri() + "#capture")
        initial = page.locator("main").get_attribute("data-state")
        if initial != "form":
            raise RuntimeError("Expected a fresh staged app")
        image = None
        previous_pos = previous_dom = previous_state = None
        with subprocess.Popen(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "image2pipe",
                "-framerate",
                str(FPS),
                "-vcodec",
                "png",
                "-i",
                "pipe:0",
                "-an",
                "-c:v",
                "libx264",
                "-threads",
                "3",
                "-tune",
                "stillimage",
                "-preset",
                "medium",
                "-crf",
                "18",
                "-g",
                str(FPS),
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                "-map_metadata",
                "-1",
                str(path),
            ],
            stdin=subprocess.PIPE,
        ) as encoder:
            assert encoder.stdin is not None
            for ms in range(0, 36000, STEP):
                if ms:
                    page.clock.run_for(STEP)
                t = ms % 18000
                xy = position(t)
                if xy != previous_pos:
                    page.mouse.move(*xy)
                if t in (1900, 8000, 14000):
                    page.mouse.click(*xy)
                if 2300 <= t < 2300 + 150 * len(EMAIL) and (t - 2300) % 150 == 0:
                    page.keyboard.type(EMAIL[(t - 2300) // 150])
                dom = page.evaluate("""() => [document.querySelector('main').dataset.state,
                    document.querySelector('input').value, document.querySelector('form button').textContent,
                    document.activeElement.tagName]""")
                if dom[0] != previous_state:
                    events.append([ms, dom[0]])
                    print("observed:", ms, dom[0], flush=True)
                    previous_state = dom[0]
                if xy != previous_pos or dom != previous_dom:
                    image = page.screenshot(type="png", caret="hide")
                if image is None:
                    raise RuntimeError("No frame captured")
                encoder.stdin.write(image)
                previous_pos, previous_dom = xy, dom
                frames.append(dom[0])
            encoder.stdin.close()
            if encoder.wait():
                raise RuntimeError("ffmpeg capture failed")
        browser.close()
    expected = [
        [0, "form"],
        [8000, "pending"],
        [10000, "error"],
        [14000, "form"],
        [26000, "pending"],
        [28000, "success"],
        [32000, "form"],
    ]
    if events != expected:
        raise RuntimeError(
            f"Unexpected captured transitions: {events}. Check test app layout and input focus."
        )
    return events, frames


def labels(path, events, frames):
    """Turn observed UI transitions into binary, hand-defined replay labels, not predictions."""
    pts = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_frames",
                "-show_entries",
                "frame=best_effort_timestamp_time",
                "-of",
                "json",
                str(path),
            ]
        )
    )
    times = [round(float(f["best_effort_timestamp_time"]) * 1000) for f in pts["frames"]]
    if times != list(range(0, 36000, STEP)):
        raise RuntimeError("Unexpected video timestamp mapping")
    observations = []
    anchors = [t for t, state in events if state == "pending"]
    outcomes = [t for t, state in events if state in ("error", "success")]
    resets = [t for t, state in events if t and state == "form"]
    starts = [events[0][0], resets[0] + 4000]
    ids = ["a", "b"]
    attempts = [
        {
            "id": ids[i],
            "start_ms": starts[i],
            "end_ms": resets[i],
            "anchor_ms": anchors[i],
            "outcome_ms": outcomes[i],
            "outcome": frames[outcomes[i] // STEP],
        }
        for i in (0, 1)
    ]
    with subprocess.Popen(
        [
            "ffmpeg",
            "-v",
            "error",
            "-threads",
            "2",
            "-i",
            str(path),
            "-vf",
            "select=not(mod(n\\,5)),scale=180:100:flags=area,format=gray",
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "pipe:1",
        ],
        stdout=subprocess.PIPE,
    ) as proc:
        assert proc.stdout is not None
        for ms in times[::5]:
            frame = proc.stdout.read(180 * 100)
            if len(frame) != 18000:
                raise RuntimeError("Incomplete probe frame")
            tiny = Image.frombytes("L", (180, 100), frame).resize((9, 8), Image.Resampling.BOX)
            bits = [
                tiny.getpixel((x, y)) > tiny.getpixel((x + 1, y))
                for y in range(8)
                for x in range(8)
            ]
            perceptual = f"{sum(1 << i for i, bit in enumerate(bits) if bit):016x}"
            state = frames[ms // STEP]
            values = {
                "task_start": any(s <= ms < a for s, a in zip(starts, anchors)),
                "action": any(0 <= ms - a < 500 for a in anchors),
                "waiting": state == "pending",
                "error": state == "error",
                "success": state == "success",
                "clear": True,
                "reset": any(0 <= ms - r < 500 for r in resets),
            }
            observations.append(
                {
                    "timestamp_ms": ms,
                    "scores": {k: int(v) for k, v in values.items()},
                    "phash": perceptual,
                    "frame_hash": hashlib.sha256(frame).hexdigest(),
                }
            )
        if proc.wait():
            raise RuntimeError("ffmpeg label extraction failed")
    manifest = {
        "schema_version": 1,
        "origin": "sample_hand_labeled",
        "task": "Join the waitlist",
        "success": "A confirmation says I joined.",
        "duration_ms": times[-1] + STEP,
        "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "attempts": attempts,
        "pair": {
            "left": "a",
            "right": "b",
            "offset_ms": max(t - a for t, a in zip(outcomes, anchors)),
        },
        "outputs": [
            {"file": "demo.mp4", "source": "b", "range_ms": [starts[1], resets[1]]},
            {
                "file": "evidence/attempt-a.mp4",
                "source": "a",
                "range_ms": [max(anchors[0] - 5000, starts[0]), min(outcomes[0] + 3000, resets[0])],
            },
        ],
    }
    return manifest, observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New or empty target directory")
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("Refusing to overwrite existing capture files")
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        video = Path(tmp) / "source.mp4"
        events, frames = capture(video)
        manifest, observations = labels(video, events, frames)
        write_json(out / "observations.json", observations)
        write_json(out / "manifest.json", manifest)
        video.replace(out / "source.mp4")
    print(f"Verified {len(observations)} offline observations; capture saved to {out}")


if __name__ == "__main__":
    main()
