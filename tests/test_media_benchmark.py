"""Run directly to measure real local preparation & rendering, never Gemini.

    python tests/test_media_benchmark.py

Not part of pytest's fast suite. No key is accessed and no requests are sent.
"""

from __future__ import annotations

import json
import math
import os
import platform
import statistics
import subprocess
import tempfile
from pathlib import Path
from time import perf_counter
from typing import Any

import cv2
import numpy

from takefork.media import SAMPLER_VERSION, export_bundle, preview, sample_frames, sample_plan
from takefork.providers import MODEL, make_plan
from takefork.providers.decisions import questions_for, request_bytes

BASE = Path(__file__).resolve().parents[1] / "examples" / "sample"
CLIP = BASE / "source.mp4"
SPEC = json.loads((BASE / "manifest.json").read_text(encoding="utf-8"))
RUNS = 7


def measurement(action: str) -> tuple[float, dict[str, Any]]:
    """Prepare each run in an empty temporary workspace."""
    with tempfile.TemporaryDirectory() as td:
        start = perf_counter()
        info: dict[str, Any] = {}
        if action == "preview":
            info["jpeg_size"] = len(preview(CLIP))
        elif action == "render":
            result = export_bundle(CLIP, td, SPEC, evidence_approved=True)
            info["durations_ms"] = [row["duration_ms"] for row in result["outputs"]]
        else:
            if action == "adaptive":
                rows, extra = sample_plan(CLIP, temp_dir=td)
            else:
                rows, extra = sample_frames(CLIP, temp_dir=td, mode="uniform"), []
            plan = make_plan(
                rows,
                task=SPEC["task"],
                success=SPEC["success"],
                source_sha256=SPEC["source_sha256"],
                included=[[0, SPEC["duration_ms"]]],
                max_requests=60,
                refine_frames=extra,
                sampler_version=SAMPLER_VERSION
                if action == "adaptive"
                else "uniform-1hz-benchmark",
            )
            times = {f.timestamp_ms for f in plan.frames}
            info = {
                "primary_frames": len(plan.frames),
                "possible_refinements": len(plan.refine_frames),
                "planned_requests": len(plan.windows),
                "images_including_context": sum(len(w.inputs) for w in plan.windows),
                "base_request_bytes": sum(
                    len(request_bytes(plan, w, questions_for(plan, w))) for w in plan.windows
                ),
                "covered_event_pts": sum(
                    a[k] in times for a in SPEC["attempts"] for k in ("anchor_ms", "outcome_ms")
                ),
                "unscanned_ms": sum(b - a for a, b in plan.unscanned),
            }
        return (perf_counter() - start) * 1000, info


def main() -> None:
    result: dict[str, Any] = {
        "environment": {
            "python": platform.python_version(),
            "os": platform.system(),
            "arch": platform.machine(),
            "cpus_visible": os.cpu_count(),
            "opencv": cv2.__version__,
            "numpy": numpy.__version__,
            "ffmpeg": subprocess.check_output(
                ["ffmpeg", "-version"], text=True, timeout=10
            ).splitlines()[0],
        },
        "sampler": SAMPLER_VERSION,
        "model_for_request_construction_only": MODEL,
        "recordings": 1,
        "source_sha256": SPEC["source_sha256"],
        "source_ms": SPEC["duration_ms"],
        "warm_repetitions": RUNS,
        "network_calls": 0,
    }
    for action in ("preview", "adaptive", "uniform", "render"):
        cold, detail = measurement(action)
        warm = [measurement(action)[0] for _ in range(RUNS)]
        result[action] = {
            "first_ms": round(cold, 2),
            "warm_p50_ms": round(statistics.median(warm), 2),
            "warm_p95_ms": round(sorted(warm)[math.ceil(0.95 * len(warm)) - 1], 2),
            **detail,
        }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
