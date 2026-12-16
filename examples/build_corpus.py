"""Record the staged development and holdout sets locally. Never calls a provider.

A different layout is reserved for the holdout. The two sets share task semantics.
Review the labels independently before using either set to claim model quality.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parent / "mock-workflows/index.html"
STEP = 100
WORKFLOWS = {
    "form": (
        "Register for a workshop",
        "Registration confirmed.",
        "Registration failed. Try again.",
    ),
    "import": ("Import inventory CSV", "Imported 2 rows.", "Couldn’t import the CSV."),
    "settings": ("Save weekly digest", "Settings saved.", "Couldn’t save your settings."),
    "search": (
        "Search the catalog for Field Notes",
        "1 result: Field Notes",
        "Search failed. Try again.",
    ),
    "checkout": ("Place a test order", "Test order confirmed.", "Test order failed."),
}
CASES = {
    "development": {"retry": ("error", "success"), "once": ("success",)},
    "holdout": {
        "retry": ("error", "success"),
        "reverse": ("success", "error"),
        "unrelated": ("success",),
        "failed": ("error",),
    },
}


def fill(page, workflow):
    field = page.locator("#control")
    if workflow == "form":
        field.fill("demo@example.test")
    elif workflow == "search":
        field.fill("Field Notes")
    elif workflow == "import":
        field.set_input_files(
            {
                "name": "inventory.csv",
                "mimeType": "text/csv",
                "buffer": b"item,count\npaper,4\npen,2\n",
            }
        )
    else:
        field.select_option(index=1)


def encode(target, chunks, ms):
    """Encode only browser screenshots; confirm that every PTS matches the observed state clock."""
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-n",
            "-f",
            "image2pipe",
            "-framerate",
            str(1000 // STEP),
            "-vcodec",
            "png",
            "-i",
            "pipe:0",
            "-an",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-g",
            "10",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-map_metadata",
            "-1",
            str(target),
        ],
        input=b"".join(chunks),
        check=True,
    )
    ff = subprocess.check_output(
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
            str(target),
        ]
    )
    stamps = [
        round(1000 * float(frame["best_effort_timestamp_time"]))
        for frame in json.loads(ff)["frames"]
    ]
    if stamps != list(range(0, ms, STEP)):
        raise ValueError("Unexpected output clock")
    return hashlib.sha256(target.read_bytes()).hexdigest()


def capture(page, split, workflow, case, outcomes, number, folder):
    delays = [1000 + 200 * ((number + i) % 6) for i in range(len(outcomes))]
    if case == "retry":
        delays[1] = 3000 + 100 * (number % 5)
    query = urlencode(
        {
            "workflow": workflow,
            "split": split,
            "outcomes": ",".join(outcomes),
            "delays": ",".join(map(str, delays)),
            "distractor": "yes" if case == "unrelated" else "no",
        }
    )
    page.goto(APP.as_uri() + "?" + query)
    chunks: list[bytes] = []
    attempts: list[dict[str, Any]] = []
    outputs: list[dict[str, Any]] = []
    ms = 0

    def hold(duration):
        nonlocal ms
        assert duration % STEP == 0
        if page.evaluate("document.body.scrollHeight > 450 || document.body.scrollWidth > 800"):
            raise ValueError("A workflow overflowed its capture")
        image = page.screenshot(type="png", caret="hide")
        chunks.append(image * (duration // STEP))
        # No animations are present. Verify no result changed within this held state.
        before = page.locator("main").inner_text()
        page.clock.run_for(duration - STEP)
        if page.locator("main").inner_text() != before:
            raise ValueError("Result changed earlier than expected")
        page.clock.run_for(STEP)
        ms += duration

    task, success, error = WORKFLOWS[workflow]
    for i, desired in enumerate(outcomes):
        if i:
            page.locator("#reset").click()
            hold(900)
        start = ms
        hold(1200 + (number % 4) * 200)
        fill(page, workflow)
        hold(1200 + (i + number) % 3 * 300)
        submit = page.locator("button[type=submit]")
        submit.hover()
        hold(500)
        anchor = ms
        submit.click()
        if not submit.is_disabled():
            raise ValueError("Submit did not trigger a pending state")
        hold(delays[i])
        result = page.locator("output")
        if not result.is_visible():
            raise ValueError("No result at expected frame")
        observed = {success: "success", error: "error"}[result.inner_text()]
        if observed != desired:
            raise ValueError(f"Expected {desired}, saw {observed}")
        onset = ms
        hold(3200)
        tag = "ab"[i]
        attempts.append(
            {
                "id": tag,
                "start_ms": start,
                "end_ms": ms,
                "anchor_ms": anchor,
                "outcome_ms": onset,
                "outcome": observed,
            }
        )
        demo = observed == "success"
        outputs.append(
            {
                "file": "demo.mp4" if demo else f"evidence/attempt-{tag}.mp4",
                "source": tag,
                "range_ms": [start, ms]
                if demo
                else [max(start, anchor - 5000), min(ms, onset + 3000)],
            }
        )

    folder.mkdir(parents=True)
    digest = encode(folder / "source.mp4", chunks, ms)
    record = {
        "schema_version": 1,
        "origin": "staged_ui_transitions",
        "workflow": workflow,
        "split": split,
        "task": task,
        "success": success,
        "duration_ms": ms,
        "source_sha256": digest,
        "attempts": attempts,
        "outputs": outputs,
    }
    if len(attempts) == 2:
        record["pair"] = {
            "left": next(a["id"] for a in attempts if a["outcome"] == "error"),
            "right": next(a["id"] for a in attempts if a["outcome"] == "success"),
            "offset_ms": max(a["outcome_ms"] - a["anchor_ms"] for a in attempts),
        }
    write_json(folder / "labels.json", record)
    return record


def write_json(target, obj):
    target.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def review_index(folder, rows):
    # Keep labels out of the review surface so a reviewer can mark events independently.
    cards = []
    for item, record in rows:
        src = f"{item}/source.mp4"
        cards.append(
            f"<section><h2>{html.escape(record['task'])}</h2>"
            f"<p>Expected: {html.escape(record['success'])}</p>"
            f'<video controls preload="none" width="800" src="{src}"></video>'
            f'<p><a href="{src}">Recording</a> · <a href="{item}/labels.json">Check labels after reviewing</a></p></section>'
        )
    (folder / "review.html").write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        "<title>Offline recording review</title>"
        "<style>body{margin:3rem auto;max-width:810px;font:18px/1.5 sans-serif}"
        "video{max-width:100%}section{border-top:1px solid #adb6bf}</style>"
        "<h1>Staged recording review</h1><p>Before reading the labels, note each submit time, "
        "visible outcome, first outcome time, usable range and whether the attempts form a pair.</p>"
        + "".join(cards)
        + "</html>",
        encoding="utf-8",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, required=True, help="Empty directory outside the checkout"
    )
    args = parser.parse_args()
    out = args.out.resolve()
    if out.is_relative_to(APP.parents[2]):
        parser.error("Keep videos outside the checkout")
    out.mkdir(exist_ok=True, parents=True)
    if any(out.iterdir()):
        parser.error("Use a new or empty directory")
    all_splits = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_EXECUTABLE"))
        page = browser.new_page(offline=True, viewport={"width": 800, "height": 450})
        page.clock.install(time=1700000000)
        page.clock.pause_at(1700000002)
        for split, cases in CASES.items():
            rows: list[tuple[str, dict[str, Any]]] = []
            for workflow in WORKFLOWS:
                for case, outcomes in cases.items():
                    item = f"{workflow}-{case}"
                    record = capture(
                        page, split, workflow, case, outcomes, len(rows), out / split / item
                    )
                    rows.append((item, record))
                    print(split, item, record["duration_ms"], "ms", flush=True)
            review_index(out / split, rows)
            pairs = sum("pair" in record for _, record in rows)
            all_splits[split] = {
                "recordings": len(rows),
                "eligible_pairs": pairs,
                "negative_recordings": len(rows) - pairs,
                "labels": [f"{split}/{item}/labels.json" for item, _ in rows],
            }
        browser.close()
    write_json(out / "manifest.json", all_splits)
    print("Staged stimuli only. No provider calls, independent review or quality claims.")


if __name__ == "__main__":
    main()
