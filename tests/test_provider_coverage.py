"""Offline sampling comparison for the generated development split only.

Run directly: python tests/test_provider_coverage.py ../scratch-corpus
No holdout access, inference, key, or network. Counts planned timestamps,
not model performance. See docs/live-evaluation.md.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from takefork import media
from takefork.providers import MODEL, make_plan
from takefork.providers.decisions import questions_for, request_bytes


def measure(corpus: Path) -> dict[str, object]:
    folder = corpus / "development"
    labels = sorted(folder.glob("*/labels.json"))
    if len(labels) != 10:
        raise ValueError("Expected ten development recordings. Run examples/build_corpus.py first.")
    variants = ("adaptive", "uniform")
    totals: dict[str, Counter[str]] = {key: Counter() for key in variants}
    for path in labels:
        truth = json.loads(path.read_text(encoding="utf-8"))
        source = path.parent / "source.mp4"
        info = media.probe(source)
        if (
            truth["origin"] != "staged_ui_transitions"
            or truth["split"] != "development"
            or info["sha256"] != truth["source_sha256"]
            or info["duration_ms"] != truth["duration_ms"]
        ):
            raise ValueError("Development capture does not match its labels.")
        for variant in variants:
            if variant == "adaptive":
                frames, optional = media.sample_plan(source)
                version = media.SAMPLER_VERSION
            else:
                frames = media.sample_frames(source, mode="uniform")
                optional = []
                version = "uniform-1hz-jpeg-v1"
            plan = make_plan(
                frames,
                task=truth["task"],
                success=truth["success"],
                source_sha256=info["sha256"],
                included=[[0, info["duration_ms"]]],
                sampler_version=version,
                refine_frames=optional,
                max_requests=60,
            )
            times = [f.timestamp_ms for f in plan.frames]
            bucket = totals[variant]
            bucket.update(
                recordings=1,
                duration_ms=info["duration_ms"],
                primary_pts=len(times),
                context_inclusive_images=sum(len(w.inputs) for w in plan.windows),
                requests_prepared=plan.planned_requests,
                request_body_bytes=sum(
                    len(request_bytes(plan, w, questions_for(plan, w))) for w in plan.windows
                ),
                optional_frames=len(plan.refine_frames),
                unscanned_ms=sum(b - a for a, b in plan.unscanned),
            )
            for attempt in truth["attempts"]:
                action, outcome = attempt["anchor_ms"], attempt["outcome_ms"]
                bucket.update(
                    labeled_attempts=1,
                    action_exact=int(action in times),
                    outcome_exact=int(outcome in times),
                    outcome_sampled_within_1s=int(
                        any(outcome <= t <= outcome + 1000 and t < attempt["end_ms"] for t in times)
                    ),
                )
    return {
        "scope": "Development timestamps only, not detections or model accuracy.",
        "provider_calls": 0,
        "model_for_body_preparation_only": MODEL,
        "sampler": media.SAMPLER_VERSION,
        "max_requests_per_plan": 60,
        **totals,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    print(json.dumps(measure(parser.parse_args().corpus), indent=2))
