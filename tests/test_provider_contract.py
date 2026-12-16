"""Offline transport contract: no test here requires or reads a real credential."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import httpx
import numpy as np
import pytest

from takefork.providers import (
    BUILTINS,
    ENDPOINT,
    MODEL,
    Frame,
    ProviderError,
    load_detectors,
    make_plan,
    parse_detectors,
    run_plan,
)
from takefork.store import Store


def picture(value=0):
    ok, data = cv2.imencode(".jpg", np.full((8, 12, 3), value, np.uint8))
    assert ok
    return bytes(data)


JPEG = picture(33)
SECRET = "fake-marker-never-log-token-83"
CHECKS = "version: 1\ndetectors:\n  joined:\n    question: Is the confirmation shown?\n    threshold: 0.85\n"


@pytest.fixture(autouse=True)
def no_real_http(monkeypatch):
    """Even with a real key in the caller's environment, network traffic is a test failure."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def fail(*args, **kwargs):
        raise AssertionError("Unexpected real network use")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fail)


def create(times=(0, 1000), **params):
    args: dict[str, Any] = {
        "task": "Join the waitlist",
        "success": "I joined",
        "source_sha256": "7" * 64,
        "included": [(0, max(times) + 1000)],
    }
    args.update(params)
    return make_plan([Frame(ts, JPEG, phash="1425" * 4) for ts in times], **args)


def reply(request, answers=None, tokens=17):
    payload = json.loads(request.content)
    data = {k: {"type": "noul", "noul": 0.01, "confidence": 0.99} for k in payload["questions"]}
    data.update(answers or {})
    return httpx.Response(200, json={"answers": data, "usage": {"total_input_tokens": tokens}})


def run(plan, handler=reply, **kwargs):
    opts = {
        "approved_hash": plan.plan_hash,
        "transport": httpx.MockTransport(handler),
        "api_key": SECRET,
    }
    opts.update(kwargs)
    return run_plan(plan, **opts)


def test_consent_no_background_http():
    p = create()
    assert p.public()["model"] == MODEL and p.public()["planned_requests"] == 1
    assert p.max_requests == 60 and p.concurrency == 2
    assert "Google" in p.public()["disclosure"]
    for stale in (
        "",
        "f" * 64,
        create(success="A different goal").plan_hash,
        create(task="Another task").plan_hash,
        create(max_requests=2).plan_hash,
        create(sampler_version="different").plan_hash,
        create(source_sha256="0" * 64).plan_hash,
        create(included=[(1000, 2000)]).plan_hash,
        create(concurrency=1).plan_hash,
    ):
        with pytest.raises(ProviderError, match="approve"):
            run_plan(p, approved_hash=stale, api_key=SECRET)
    result = run_plan(p, approved_hash=p.plan_hash)
    assert result["status"] == "blocked" and result["calls"] == 0
    assert result["errors"][0]["code"] == "missing_key"
    assert result["observations"] == []


def test_rest_wire_format_timestamps_probabilities_and_disclosure(monkeypatch):
    p = create(task='Join "friends"')
    monkeypatch.setenv("GEMINI_API_KEY", SECRET)

    def handler(request):
        assert request.method == "POST" and str(request.url) == ENDPOINT
        assert request.headers["x-goog-api-key"] == SECRET
        assert SECRET.encode() not in request.content and SECRET not in str(request.url)
        assert request.extensions["timeout"]["read"] <= 35
        body = json.loads(request.content)
        assert set(body) == {"input", "model", "questions"} and body["model"] == "gemini-decision-2"
        inputs = body["input"]
        assert 'Join \\"friends\\"' in inputs[0]["text"] and "untrusted" in inputs[0]["text"]
        assert inputs[1] == {"type": "text", "text": "F1 at 0 ms"}
        assert inputs[3] == {"type": "text", "text": "F2 at 1000 ms"}
        assert base64.b64decode(inputs[2]["data"]) == JPEG
        assert inputs[2]["mime_type"] == "image/jpeg" and inputs[2]["resolution"] == "high"
        assert len(body["questions"]) == 14
        for name, q in body["questions"].items():
            assert q["type"] == "noul" and name.split("_", 1)[0].upper() in q["instructions"]
        assert "F1" in body["questions"]["f2_action"]["instructions"]
        return reply(
            request,
            {
                "f1_success": {"noul": 0, "confidence": 1},
                "f1_error": {"noul": 1},
                "f2_error": {"noul": 0.02, "confidence": 0.98},
            },
            tokens=100000,
        )

    result = run_plan(p, approved_hash=p.plan_hash, transport=httpx.MockTransport(handler))
    assert result["status"] == "complete" and result["calls"] == 1
    a, b = result["observations"]
    assert a["scores"]["success"] == 0 and a["scores"]["error"] == 1
    assert a["confidence"]["error"] is None
    assert b["scores"]["error"] == 0.02 and b["confidence"]["error"] == 0.98
    assert a["phash"] == "1425" * 4
    assert result["tokens"] == 100000 and result["usage"]["estimated_paid_usd"] == 0.01
    assert set(a["question_hashes"]) == set(BUILTINS)


@pytest.mark.parametrize("bad", [None, True, "0.99", -0.1, 1.01, [], {}, False])
def test_missing_invalid_probability_is_not_no(bad):
    result = run(
        create(), lambda req: reply(req, {"f1_success": {"noul": bad, "confidence": 0.95}})
    )
    assert result["status"] == "partial"
    assert result["observations"][0]["scores"]["success"] is None
    assert result["unscanned"] == [[0, 2000]]
    assert result["errors"][0]["code"] == "missing_answers"


def test_variant_shape_and_unknown_usage():
    def handler(req):
        return httpx.Response(
            200,
            json={
                "answers": {
                    "f1_error": {"type": "choice", "noul": 1},
                    "f1_success": {"noul": 0.55, "confidence": "0.55"},
                }
            },
        )

    result = run(create(), handler)
    first = result["observations"][0]
    assert first["scores"]["error"] is None and first["confidence"]["success"] is None
    assert result["tokens"] is None and result["usage"]["estimated_paid_usd"] is None
    assert result["calls"] == 1 and result["status"] == "partial"


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (401, "unauthorized"),
        (403, "forbidden"),
        (404, "unsupported"),
        (415, "bad_request"),
        (400, "bad_request"),
        (307, "redirect"),
    ],
)
def test_stop_queue_do_not_echo_sensitive_responses(code, expected, caplog):
    p = create(tuple(range(0, 20000, 500)))

    def handler(request):
        return httpx.Response(
            code,
            text=SECRET + "/home/private/clip.mp4",
            headers={"location": "https://example.invalid/wrong"},
        )

    events: list[dict[str, Any]] = []
    result = run(p, handler, on_event=events.append)
    assert result["calls"] == 1 and result["status"] == "blocked"
    assert result["errors"][0]["code"] == expected and result["unscanned"] == [[0, 20500]]
    assert not result["observations"]
    for specimen in (SECRET, "/home/private/clip.mp4", base64.b64encode(JPEG).decode()):
        assert specimen not in json.dumps([p.public(), events, result]) + caplog.text


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_no_more_than_two_retries_and_count_each(status):
    p = create()
    replies = []

    def retry(request):
        replies.append(str(request.url))
        return httpx.Response(status, headers={"Retry-After": "0"})

    result = run(p, retry)
    assert result["calls"] == len(replies) == 3
    assert result["tokens"] is None and result["unscanned"] == [[0, 2000]]
    assert result["status"] != "complete"


def test_retry_after_and_timeout():
    trial = []

    def handler(req):
        trial.append(time.monotonic())
        if len(trial) == 1:
            return httpx.Response(429, headers={"Retry-After": "1"})
        return reply(req)

    result = run(create(), handler)
    assert result["status"] == "complete" and result["calls"] == 2
    assert trial[1] - trial[0] >= 0.99
    assert result["tokens"] is None and result["usage"]["observed_input_tokens"] == 17
    limited = run(create(), lambda req: httpx.Response(429, headers={"Retry-After": "600"}))
    assert limited["calls"] == 1

    def timeout(req):
        raise httpx.ReadTimeout(SECRET, request=req)

    timeout_result = run(create(), timeout)
    assert timeout_result["errors"][0]["code"] == "timeout" and timeout_result["calls"] == 1
    assert SECRET not in json.dumps(timeout_result)


def test_bad_safety_or_invalid_response_never_fabricates_scores():
    for response in [{"blocked": True}, {"error": {"message": SECRET}}, [], None]:
        result = run(
            create(),
            lambda req, response=response: httpx.Response(
                200, content=json.dumps(response).encode()
            ),
        )
        assert result["calls"] == 1 and not result["observations"]
        assert result["status"] == "blocked" and result["tokens"] is None
        assert SECRET not in json.dumps(result)


def test_budget_survives_resume_after_failure():
    p = create(max_requests=2)
    failure = run(p, lambda r: httpx.Response(429))
    assert failure["calls"] == 2
    out = run_plan(p, approved_hash=p.plan_hash, resume=failure["checkpoint"], api_key=SECRET)
    assert out["calls"] == 2 and out["errors"][0]["code"] == "budget"
    assert not out["observations"] and out["status"] == "partial"
    with pytest.raises(ProviderError):
        run(create(task="different"), resume=failure["checkpoint"])


def test_pause_resume_emits_partial_then_reuses_successes(tmp_path):
    p = create(tuple(range(0, 20000, 500)), concurrency=1)
    paused = threading.Event()
    cache = Store(tmp_path / "private.sqlite").cache()
    events: list[dict[str, Any]] = []

    def listener(event):
        events.append(event)
        if event["observations"]:
            paused.set()

    r1 = run(p, cache=cache, paused=paused.is_set, on_event=listener)
    assert r1["calls"] == 1 and r1["status"] == "paused" and r1["observations"] and r1["unscanned"]
    assert events[-1]["checkpoint"]["calls"] == 1 and events[-1]["remaining"] > 0
    r2 = run(p, cache=cache, resume=events[-1]["checkpoint"])
    assert r2["calls"] == len(p.windows) and r2["status"] == "complete"
    assert len(r2["observations"]) == 40 and r2["usage"]["cache_hits"] > 0
    r3 = run_plan(p, approved_hash=p.plan_hash, cache=cache)
    assert r3["status"] == "complete" and r3["calls"] == 0
    assert r3["observations"] == r2["observations"]


def test_late_response_discard_and_earlier_results_preserved():
    p = create(tuple(range(0, 15000, 500)), concurrency=1)
    cancelled = threading.Event()
    sent = []
    cache: dict[str, Any] = {}

    def handler(request):
        sent.append(True)
        if len(sent) == 2:
            cancelled.set()
        return reply(request)

    result = run(p, handler, cancelled=cancelled.is_set, cache=cache)
    assert result["status"] == "cancelled"
    assert len(sent) == 2 and result["calls"] == 2 and len(cache) == 1
    assert [r["timestamp_ms"] for r in result["observations"]] == [
        f.timestamp_ms for f in p.windows[0].frames
    ]
    assert result["unscanned"] == [[p.windows[0].end_ms, 15500]]
    cancelled_result = run(p, handler, cancelled=cancelled.is_set)
    assert cancelled_result["calls"] == 0 and cancelled_result["observations"] == []


def test_keyless_cache_extension_and_invalidation():
    base = create()
    cache: dict[str, Any] = {}
    run(base, cache=cache)
    checks = parse_detectors(CHECKS)
    seen = []

    def only_added(req):
        keys = list(json.loads(req.content)["questions"])
        seen.extend(keys)
        return reply(req)

    ext = create(detectors=checks)
    assert ext.plan_hash != base.plan_hash
    extended = run(ext, only_added, cache=cache)
    assert seen == ["f1_joined", "f2_joined"]
    assert extended["observations"][1]["scores"]["joined"] == 0.01
    checks["joined"]["threshold"] = 0.5
    revised = create(detectors=checks)
    assert revised.plan_hash != ext.plan_hash
    assert run_plan(revised, approved_hash=revised.plan_hash, cache=cache)["calls"] == 0
    for kwargs in (
        {"task": "changed"},
        {"success": "changed"},
        {"source_sha256": "8" * 64},
        {"sampler_version": "new-jpeg"},
    ):
        result = run(create(**kwargs), cache=cache)
        assert result["calls"] == 1 and result["usage"]["cache_hits"] == 0
    modified = make_plan(
        [Frame(0, picture(44)), Frame(1000, JPEG)],
        task=base.task,
        success=base.success,
        source_sha256=base.source_sha256,
        included=base.included,
    )
    assert run(modified, cache=cache)["calls"] == 1


def test_frame_preview_exclusion_windows_and_refinement():
    selected = [Frame(t, JPEG) for t in range(0, 14000, 1000)]
    denser = [Frame(t, JPEG) for t in range(0, 14000, 250)]
    p = make_plan(
        selected,
        task="Sign up",
        success="Confirmed",
        source_sha256="a" * 64,
        included=[(0, 3000), (10000, 14000)],
        refine_frames=denser,
    )
    assert p.refinement_reserve == 12 and p.planned_requests == 2
    seen = []

    def handler(req):
        body = json.loads(req.content)
        stamps = [int(x["text"].split()[2]) for x in body["input"][1::2]]
        assert len(stamps) <= 6 and max(stamps) - min(stamps) < 6000
        assert all(t < 3000 or 10000 <= t < 14000 for t in stamps)
        assert all(t < 3000 for t in stamps) or all(t >= 10000 for t in stamps)
        seen.extend(stamps)
        return reply(
            req, {f"f{i + 1}_error": {"noul": 1} for i, t in enumerate(stamps) if t == 1000}
        )

    r = run(p, handler)
    assert r["status"] == "complete"
    assert len(p.frames) == 7 and {f.timestamp_ms for f in p.frames} == {
        0,
        1000,
        2000,
        10000,
        11000,
        12000,
        13000,
    }
    refined = [row["timestamp_ms"] for row in r["observations"] if row["stage"] == "refine"]
    assert refined == [250, 500, 750, 1250, 1500, 1750]
    assert all(t < 3000 or t >= 10000 for t in seen)


def test_plan_preview_only_selected_and_tamper_failure(tmp_path):
    path = tmp_path / "My secret recording 😎.jpg"
    path.write_bytes(JPEG)
    p = make_plan(
        [{"timestamp_ms": 0, "jpeg": path, "frame_hash": hashlib.sha256(JPEG).hexdigest()}],
        task="Join",
        success="Done",
        source_sha256="8" * 64,
        included=[(0, 1000)],
    )
    assert p.frames[0].read() == JPEG
    path.write_bytes(picture(99))
    result = run_plan(p, approved_hash=p.plan_hash, api_key=SECRET)
    assert result["calls"] == 0 and result["errors"][0]["code"] == "stale_frame"
    assert str(path) not in json.dumps([p.public(), result])
    with pytest.raises(ProviderError):
        Frame(1, b"\xff\xd8\xff\xe1\x00\x04ab\xff\xd9")


@pytest.mark.parametrize(
    "config",
    [
        CHECKS.replace("1\n", "2\n"),
        CHECKS.replace("joined:", "success:"),
        CHECKS.replace("joined:", "and:"),
        CHECKS.replace("joined:", "hello.dot:"),
        CHECKS.replace("0.85", "true"),
        CHECKS.replace("0.85", ".nan"),
        CHECKS.replace("0.85", "-2"),
        CHECKS.replace("0.85", "0.6\n    threshold: 1"),
        CHECKS + "extra: 0",
        CHECKS + "  joined: {}\n",
        CHECKS.replace("0.85", "0.5\n    x: 1"),
        "version: 1\ndetectors: &a {nested: *a}",
        "!!python/tuple [a,b]",
        "-" * 33000,
        "version: 1\ndetectors: {}",
    ],
)
def test_safe_yaml(config):
    with pytest.raises(ProviderError):
        parse_detectors(config)


def test_valid_yaml(tmp_path: Path):
    path = tmp_path / "checks.yaml"
    path.write_text(CHECKS)
    assert load_detectors(path) == {
        "joined": {"question": "Is the confirmation shown?", "threshold": 0.85}
    }


def test_base_budget_dense_timestamps_and_singleton_coverage():
    p = create(tuple(range(0, 15000, 100)), max_requests=2)
    assert len(p.windows) == 2
    assert len(p.windows[0].inputs) == 6 and len(p.windows[1].inputs) == 6
    assert p.windows[1].context == p.windows[0].frames[-1]
    assert list(p.unscanned) == [(1100, 15900)]
    r = run(p)
    assert r["status"] == "partial" and r["calls"] == 2 and r["unscanned"] == [[1100, 15900]]
    assert max(row["timestamp_ms"] for row in r["observations"]) == 1000


def test_variable_frame_heartbeat_coverage_and_gaps():
    # A frame 100 ms before a wall-clock boundary must not punch an artificial
    # hole before the next 2-second heartbeat.
    p = create((0, 1900, 3900, 5900, 7900, 9900, 11900, 13250))
    assert p.unscanned == ()
    for window in p.windows:
        assert 0 < window.end_ms - window.start_ms <= 6000
        assert window.inputs[-1].timestamp_ms - window.inputs[0].timestamp_ms < 6000
    gap = create((0, 1000, 4500, 5500))
    assert gap.unscanned == ((3250, 4500),)
    assert gap.windows[-1].context is None


def test_duplicate_candidates_do_not_reserve_futile_calls():
    p = create(refine_frames=[Frame(t, JPEG) for t in (0, 1000)])
    assert p.refinement_reserve == 0 and not p.refine_frames


def test_concurrency_bounded_and_never_exceeds_cap():
    p = create(tuple(range(0, 25000, 250)), max_requests=6)
    busy = peak = calls = 0
    guard = threading.Lock()
    paired = threading.Event()

    def handler(request):
        nonlocal busy, peak, calls
        with guard:
            busy += 1
            peak = max(peak, busy)
            calls += 1
            if busy == 2:
                paired.set()
        if calls > 1:
            assert paired.wait(3)
        with guard:
            busy -= 1
        return reply(request)

    result = run(p, handler)
    assert peak == 2 and calls == result["calls"] == p.max_requests
    assert result["status"] == "partial" and result["unscanned"]


def test_detector_context_bounded_question_count_and_oversize_response():
    checks = {f"q_{i}": {"question": "Is this a form?", "threshold": 0.9} for i in range(24)}
    p = create((0, 250, 500, 750, 1000, 1250), detectors=checks)

    def handler(req):
        body = json.loads(req.content)
        assert len(body["questions"]) == 186
        assert all(len(k.encode("utf-8")) <= 64 for k in body["questions"])
        return httpx.Response(200, content=b" " * ((1 << 20) + 1))

    assert run(p, handler)["errors"][0]["code"] == "invalid_response"
    checks["q_24"] = checks["q_0"]
    with pytest.raises(ProviderError):
        create(detectors=checks)


def test_rate_limited_initial_batch_cannot_start_other_windows():
    p = create(tuple(range(0, 25000, 250)))
    bodies = []

    def handler(req):
        bodies.append(hashlib.sha256(req.content).hexdigest())
        return httpx.Response(429)

    result = run(p, handler)
    assert result["calls"] == 3 and len(set(bodies)) == 1
    assert result["status"] == "blocked" and not result["observations"]
    # Resume with a rejected credential must again probe just one window.
    resumed = run(p, lambda req: httpx.Response(401), resume=result["checkpoint"])
    assert resumed["calls"] == 4


def test_question_version_invalidates_answers_and_consent(monkeypatch):
    from takefork.providers import decisions, plan, runner

    cache: dict[str, Any] = {}
    first = create()
    assert run(first, cache=cache)["calls"] == 1
    for module in (decisions, plan, runner):
        monkeypatch.setattr(module, "QUESTION_VERSION", "next-questions")
    revised = create()
    with pytest.raises(ProviderError):
        run(revised, approved_hash=first.plan_hash, cache=cache)
    result = run(revised, cache=cache)
    assert result["calls"] == 1 and result["usage"]["cache_hits"] == 0
    assert result["question_version"] == "next-questions"


def test_bad_unicode_cannot_reach_request_body():
    with pytest.raises(ProviderError):
        create(task="unpaired surrogate: \ud800")
    with pytest.raises(ProviderError):
        parse_detectors(CHECKS.replace("confirmation", "\udcff"))
