"""Offline end-to-end regression: real SQLite and MP4, hand labels at the HTTP boundary."""

from __future__ import annotations

import json
import shutil
import threading
from contextlib import closing
from typing import Any

import httpx
import pytest

from takefork import media, providers
from takefork.api.jobs import live_analysis
from takefork.api.runtime import SAMPLE, Workspace, digest, selected_outputs
from takefork.core import query

MARKER = "fake-provider-key-must-stay-private"
FILENAME = "identifiable-recording"


def test_reopen_resume_silent_export_and_keyless_review(tmp_path, monkeypatch, caplog):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def offline(*args, **kwargs):
        pytest.fail("No real HTTP in this test")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", offline)

    manifest = json.loads((SAMPLE / "manifest.json").read_text(encoding="utf-8"))
    labels = {
        row["timestamp_ms"]: row["scores"]
        for row in json.loads((SAMPLE / "observations.json").read_text(encoding="utf-8"))
    }
    sent = []

    def fake_decisions(req):
        assert req.headers["x-goog-api-key"] == MARKER
        assert MARKER.encode() not in req.content and FILENAME.encode() not in req.content
        sent.append(len(req.content))
        body = json.loads(req.content)
        times = [int(x["text"].split()[2]) for x in body["input"][1::2]]
        answers = {}
        for key in body["questions"]:
            frame, detector = key.split("_", 1)
            at = times[int(frame[1:]) - 1]
            answers[key] = {"noul": labels[at][detector], "confidence": 1}
        return httpx.Response(200, json={"answers": answers, "usage": {"total_input_tokens": 10}})

    runner = providers.run_plan

    def mocked(*args, **kwargs):
        return runner(*args, transport=httpx.MockTransport(fake_decisions), **kwargs)

    monkeypatch.setattr(providers, "run_plan", mocked)

    project = tmp_path / "workspace"
    source = tmp_path / f"{FILENAME} 🔍.mp4"
    shutil.copyfile(SAMPLE / "source.mp4", source)
    options: dict[str, Any] = {
        "task": manifest["task"],
        "success": manifest["success"],
        "max_requests": 20,
    }
    signals = threading.Event()

    def pause_when_scored(event):
        if event.get("observations"):
            signals.set()

    with closing(Workspace(project)) as ws:
        pid = ws.register(source, "mock-contract")["id"]
        plan_hash = ws.plan(pid, **options)["plan_hash"]
        assert not sent
        paused = live_analysis(
            ws, pid, plan_hash, api_key=MARKER, progress=pause_when_scored, paused=signals.is_set
        )
        assert paused["status"] == "paused" and paused["calls"] == len(sent) == 1
        assert paused["unscanned"] and paused["observations"]

    with closing(Workspace(project)) as ws:
        assert ws.plan(pid, **options)["plan_hash"] == plan_hash
        result = live_analysis(ws, pid, plan_hash, api_key=MARKER, resume=True)
        assert result["status"] == "complete" and result["calls"] == len(sent) <= 20
        assert result["usage"]["bytes_sent"] == sum(sent)
        assert result["usage"]["cache_hits"] > 0
        assert result["tokens"] == len(sent) * 10
        review = ws.review(pid)
        assert MARKER not in json.dumps(review) and FILENAME not in json.dumps(review)
        assert [a["outcome_ms"] for a in review["attempts"]] == [10000, 28000]
        assert review["pair"]["offset_ms"] == 2000
        ranges = selected_outputs(review, True, True)
        assert len(ranges) == 2
        out = tmp_path / "result"
        ws.export(
            pid,
            out,
            review["revision"],
            demo=True,
            evidence=True,
            report=True,
            previewed=True,
            evidence_approved=True,
            ranges=ranges,
        )
        for selected in ranges:
            start, end = selected["range_ms"]
            probe = media.probe(out / selected["file"])
            assert abs(probe["duration_ms"] - (end - start)) <= 50 and not probe["has_audio"]
        for item in out.rglob("*"):
            if item.is_file():
                raw = item.read_bytes()
                assert MARKER.encode() not in raw and FILENAME.encode() not in raw
        assert digest(source) == manifest["source_sha256"]
        repeat = live_analysis(ws, pid, plan_hash, api_key="")
        assert repeat["status"] == "complete" and repeat["calls"] == 0
        assert repeat["observations"] == result["observations"]
        for expr in ("error >= 0.85", "success >= 0.85", "error >= 0.85 AND waiting < 0.30"):
            assert query(repeat["observations"], expr, duration_ms=manifest["duration_ms"])
        assert len(sent) == result["calls"]
    assert MARKER not in caplog.text and FILENAME not in caplog.text
    assert all(MARKER.encode() not in f.read_bytes() for f in project.glob("*sqlite*"))
