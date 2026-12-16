"""Opt-in live contract check on TakeFork's bundled, staged waitlist only.

No network access without --allow-send, --max-requests and the hash printed
by a matching preview. This entry point never accepts private recording paths.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from takefork import media
from takefork.core import build_review, query

from .detectors import ProviderError
from .plan import Plan, make_plan
from .runner import run_plan

Json = dict[str, Any]


def prepare(variant: str, maximum: int) -> tuple[Plan, Json]:
    folder = Path(__file__).resolve().parents[1]
    packaged = folder / "_sample"
    sample = packaged if packaged.is_dir() else folder.parents[1] / "examples" / "sample"
    manifest = json.loads((sample / "manifest.json").read_text(encoding="utf-8"))
    source = sample / "source.mp4"
    info = media.probe(source)
    if (
        manifest.get("origin") != "sample_hand_labeled"
        or info["sha256"] != manifest["source_sha256"]
        or info["duration_ms"] != manifest["duration_ms"]
    ):
        raise ProviderError("source", "The staged source does not match its manifest. Reinstall.")
    included = [[0, info["duration_ms"]]]
    if variant == "adaptive":
        frames, refine = media.sample_plan(source, included)
        version = media.SAMPLER_VERSION
    elif variant == "uniform":
        frames = media.sample_frames(source, included, mode="uniform")
        refine = []
        version = "uniform-1hz-jpeg-v1"
    else:
        raise ProviderError("sampling", "Unknown sampling strategy.")
    plan = make_plan(
        frames,
        task=manifest["task"],
        success=manifest["success"],
        source_sha256=info["sha256"],
        included=included,
        max_requests=maximum,
        sampler_version=version,
        refine_frames=refine,
    )
    return plan, manifest


def summary(plan: Plan, manifest: Json) -> Json:
    info = plan.public()
    # Do not print image data, private paths or credential availability.
    return {
        "mode": "local_plan_only",
        "sample": "TakeFork staged waitlist",
        "requests_sent": 0,
        "sample_sha256": plan.source_sha256,
        "duration_ms": manifest["duration_ms"],
        "base_pts_ms": [f.timestamp_ms for f in plan.frames],
        "optional_pts_ms": [f.timestamp_ms for f in plan.refine_frames],
        **{
            k: info[k]
            for k in (
                "plan_hash",
                "model",
                "sampler_version",
                "question_version",
                "task",
                "success",
                "detectors",
                "disclosure",
                "terms",
                "price",
                "planned_requests",
                "max_requests",
                "refinement_reserve",
                "unscanned",
            )
        },
    }


def evaluate_run(plan: Plan, manifest: Json, approval: str) -> tuple[int, Json]:
    # Import validation helpers *before* any billable work, not after dispatch.
    from takefork.core.evaluation import evaluate

    cache: Json = {}
    result = run_plan(plan, approved_hash=approval, cache=cache)
    rows = result["observations"]
    review = build_review(
        rows,
        manifest["duration_ms"],
        origin="live",
        run_id="staged-live",
        unscanned=result["unscanned"],
    )
    metrics = evaluate(manifest, review, unscanned=result["unscanned"])
    queries = (
        "error >= 0.85",
        "success >= 0.85",
        "error >= 0.85 AND waiting < 0.30",
    )
    hits = (
        {q: len(query(rows, q, duration_ms=manifest["duration_ms"])) for q in queries}
        if rows
        else None
    )
    # Deliberately supply no key, irrespective of the environment. Never spend a
    # second authorization to establish a warm-cache measurement.
    warm = None
    if result["status"] == "complete":
        another = run_plan(plan, approved_hash=approval, cache=cache, api_key="")
        warm = {
            "calls": another["calls"],
            "elapsed_ms": another["usage"]["elapsed_ms"],
            "same_observations": another["observations"] == rows,
        }
    info = {
        "mode": "live_staged_recording",
        "status": result["status"],
        "model": result["model"],
        "sampler": plan.sampler_version,
        "question_version": result["question_version"],
        "adapter_version": result["adapter_version"],
        "sample_sha256": plan.source_sha256,
        "plan_hash": plan.plan_hash,
        "max_requests": plan.max_requests,
        "usage": result["usage"],
        "observed_frames": len(rows),
        "unscanned": result["unscanned"],
        "provider_errors": result["errors"],
        "observed_attempts": [
            {
                k: x[k]
                for k in (
                    "id",
                    "anchor_ms",
                    "outcome",
                    "outcome_ms",
                    "uncertainty_ms",
                    "review_reason",
                )
            }
            for x in review["attempts"]
        ],
        "observed_pair": review["pair"],
        "sample_metrics": metrics,
        "local_query_matches": hits,
        "keyless_cache": warm,
        "scope": "One staged recording. Not holdout accuracy or a release pass.",
    }
    if result["status"] != "complete":
        return (3 if result["status"] == "blocked" else 4), info
    # A machine-proposed pair is never marked confirmed. Only a user's
    # manual choice should do that. Check the observed timing, not that flag.
    actual = review["attempts"]
    expected = manifest["attempts"]
    timing_ok = len(actual) == len(expected) and all(
        a["outcome"] == b["outcome"]
        and a["anchor_ms"] is not None
        and abs(a["anchor_ms"] - b["anchor_ms"]) <= 1000
        for a, b in zip(actual, expected, strict=True)
    )
    if (
        not warm
        or warm["calls"]
        or not warm["same_observations"]
        or not isinstance(review["pair"], dict)
        or not timing_ok
        or review["pair"].get("offset_ms") is None
        or abs(review["pair"]["offset_ms"] - manifest["pair"]["offset_ms"]) > 1000
        or metrics["events"]["correct"] != len(manifest["attempts"])
        or metrics["events"]["predicted"] != len(manifest["attempts"])
        or metrics["false_successes"]
        or metrics["pairs"]["correct"] != 1
        or result["tokens"] is None
    ):
        return 5, info
    return 0, info


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-requests", type=int, required=True)
    parser.add_argument("--variant", choices=("adaptive", "uniform"), default="adaptive")
    parser.add_argument("--allow-send", action="store_true")
    parser.add_argument("--approve-plan", metavar="SHA256")
    args = parser.parse_args(argv)
    if not 1 <= args.max_requests <= 60:
        parser.error("Choose 1–60 requests.")
    if args.allow_send != bool(args.approve_plan):
        parser.error("Sending requires both --allow-send and --approve-plan SHA256.")
    started = time.monotonic()
    try:
        plan, manifest = prepare(args.variant, args.max_requests)
        if not args.allow_send:
            print(json.dumps(summary(plan, manifest), indent=2))
            return 0
        code, details = evaluate_run(plan, manifest, args.approve_plan)
        details["total_elapsed_ms"] = round((time.monotonic() - started) * 1000)
        print(json.dumps(details, indent=2))
        return code
    except ProviderError as err:
        print(str(err), file=sys.stderr)
        return 2
    except (OSError, KeyError, ValueError):
        print(
            "Cannot verify the staged recording. Check installation and dependencies.",
            file=sys.stderr,
        )
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
