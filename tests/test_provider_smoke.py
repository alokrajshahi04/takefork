"""Exercise the live verifier end to end, ONLY against a fake HTTP transport.

Staged times in this file are test inputs, not provider observations. The verifier
itself never opens observations.json or substitutes sample scores.
"""

from __future__ import annotations

import json

import httpx
import pytest

from takefork.providers import verify

FAKE = "offline-token-unused-928"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def deny(*args, **kwargs):
        raise AssertionError("Real network is not permitted in offline tests")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", deny)


@pytest.fixture(scope="module")
def staged():
    return verify.prepare("adaptive", 20)


def _simulated_reply(request, *, usage=True):
    body = json.loads(request.content)
    labels = [int(row["text"].split()[2]) for row in body["input"][1::2]]
    answers = {}
    for key in body["questions"]:
        frame, detector = key.split("_", 1)
        t = labels[int(frame[1:]) - 1]
        active = {
            "clear": True,
            "task_start": t < 8000 or 18000 <= t < 26000,
            "action": t in (8000, 26000),
            "waiting": 8000 <= t < 10000 or 26000 <= t < 28000,
            "error": 10000 <= t < 14000,
            "success": 28000 <= t < 32000,
            "reset": 14000 <= t < 18000,
        }[detector]
        answers[key] = {"noul": 0.99 if active else 0.01, "confidence": 0.98}
    return httpx.Response(
        200,
        json={
            "answers": answers,
            "usage": {"total_input_tokens": 10} if usage else {},
        },
    )


def _route(monkeypatch, handler):
    real_runner = verify.run_plan

    def run(plan, **options):
        return real_runner(plan, transport=httpx.MockTransport(handler), **options)

    monkeypatch.setattr(verify, "run_plan", run)
    monkeypatch.setenv("GEMINI_API_KEY", FAKE)


def test_verifier_local_plan_and_invalid_consent(staged, capsys, monkeypatch):
    p, manifest = staged
    monkeypatch.setattr(verify, "prepare", lambda strategy, cap: staged)
    monkeypatch.setenv("GEMINI_API_KEY", FAKE)
    assert verify.main(["--max-requests", "20"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["mode"] == "local_plan_only" and preview["requests_sent"] == 0
    assert manifest["source_sha256"] == preview["sample_sha256"]
    assert p.plan_hash == preview["plan_hash"] and p.included == ((0, 36000),)
    assert {8000, 10000, 26000, 28000} <= set(preview["base_pts_ms"])
    assert not preview["unscanned"]
    assert preview["optional_pts_ms"] and preview["refinement_reserve"] == 4
    assert FAKE not in json.dumps(preview)
    for args in (
        [],
        ["--max-requests", "0"],
        ["--max-requests", "61"],
        ["--max-requests", "20", "--allow-send"],
        ["--max-requests", "20", "--approve-plan", p.plan_hash],
    ):
        with pytest.raises(SystemExit) as exc:
            verify.main(args)
        assert exc.value.code == 2
    assert verify.main(["--max-requests", "20", "--allow-send", "--approve-plan", "stale"]) == 2


def test_uniform_needs_distinct_approval(staged):
    p, _ = staged
    control, _ = verify.prepare("uniform", 20)
    assert len(control.frames) == 36 and not control.refine_frames
    assert control.plan_hash != p.plan_hash and not control.unscanned


@pytest.mark.parametrize(("usage", "expected"), [(True, 0), (False, 5)])
def test_verifier_mocked_contract_and_local_replay(staged, monkeypatch, capsys, usage, expected):
    p, _ = staged
    sent = []

    def handler(req):
        assert req.headers["x-goog-api-key"] == FAKE
        sent.append(len(req.content))
        return _simulated_reply(req, usage=usage)

    _route(monkeypatch, handler)
    monkeypatch.setattr(verify, "prepare", lambda strategy, cap: staged)
    code = verify.main(["--max-requests", "20", "--allow-send", "--approve-plan", p.plan_hash])
    stream = capsys.readouterr()
    report = json.loads(stream.out)
    assert code == expected, report
    assert FAKE not in stream.out + stream.err
    assert report["observed_pair"]["offset_ms"] == 2000
    assert not report["observed_pair"]["confirmed"]
    assert report["sample_metrics"]["events"]["correct"] == 2
    assert report["sample_metrics"]["pairs"]["correct"] == 1
    assert not report["sample_metrics"]["pairs"]["sufficient_for_precision_claim"]
    assert len(report["local_query_matches"]) == 3 and all(report["local_query_matches"].values())
    assert not report["unscanned"] and not report["provider_errors"]
    assert report["keyless_cache"]["calls"] == 0 and report["keyless_cache"]["same_observations"]
    assert len(sent) == report["usage"]["requests"] <= 20
    assert len(sent) > p.planned_requests and report["usage"]["bytes_sent"] == sum(sent)
    assert report["usage"]["total_input_tokens"] == (len(sent) * 10 if usage else None)


def test_verifier_auth_failure_and_no_fallback(staged, monkeypatch):
    p, manifest = staged
    code, info = verify.evaluate_run(p, manifest, p.plan_hash)
    assert code == 3 and info["usage"]["requests"] == 0
    _route(monkeypatch, lambda req: httpx.Response(401, text=FAKE))
    code, info = verify.evaluate_run(p, manifest, p.plan_hash)
    assert code == 3 and info["usage"]["requests"] == 1
    assert not info["observed_attempts"] and not info["observed_pair"]
    assert (
        info["unscanned"] == [[0, 36000]] and info["provider_errors"][0]["code"] == "unauthorized"
    )
    assert info["keyless_cache"] is None
    assert info["sample_metrics"]["events"]["missed_unscanned"] == 2
    assert FAKE not in json.dumps(info)


def test_verifier_partial_response_is_not_success(staged, monkeypatch):
    p, manifest = staged
    _route(monkeypatch, lambda req: httpx.Response(200, json={"answers": {}}))
    code, info = verify.evaluate_run(p, manifest, p.plan_hash)
    assert code == 4 and info["status"] == "partial" and info["usage"]["requests"] == 1
    assert info["provider_errors"][0]["code"] == "missing_answers"
    assert info["unscanned"] == [[0, 36000]] and info["keyless_cache"] is None
    assert not info["observed_pair"]
