"""End-to-end loopback service contracts. Real media and SQLite, no live traffic."""

import base64
import json
import shutil
import threading
from unittest.mock import patch
from zipfile import ZipFile

import httpx
import pytest
from fastapi.testclient import TestClient

from takefork import media, providers
from takefork.api import create_app
from takefork.api.runtime import MAX_UPLOAD, SAMPLE, Workspace, digest

BASE = "http://127.0.0.1:7920"
SECRET = "not-a-real-key.SENTINEL-must-never-appear"
SOURCE = SAMPLE / "source.mp4"
PLAN = {
    "task": "Join the waitlist",
    "success": "Confirmation of joining",
    "included": [[6800, 12100], [25000, 29750]],
    "max_requests": 15,
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def no_network(*args, **kwargs):
        pytest.fail("Unexpected real HTTP request")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_network)


def connect(client):
    page = client.get("/")
    assert page.status_code == 200 and "app.js" in page.text
    assert "httponly" in page.headers["set-cookie"].lower()
    assert "samesite=strict" in page.headers["set-cookie"].lower()
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    session = client.get("/v1/session").json()
    client.headers["X-TakeFork-Token"] = session["token"]
    return session


@pytest.fixture
def api(tmp_path):
    with TestClient(create_app(tmp_path), base_url=BASE) as client:
        connect(client)
        yield client


def upload(api):
    response = api.post(
        "/v1/projects", content=SOURCE.read_bytes(), headers={"Content-Type": "video/mp4"}
    )
    assert response.status_code == 200, response.text
    p = response.json()
    assert p["probe"]["duration_ms"] == 36000 and p["origin"] == "manual"
    assert not p["observations"] and not p["attempts"]
    return "/v1/projects/" + p["project_id"]


def final(api, response):
    assert response.status_code == 200, response.text
    jid = response.json()["job_id"]
    assert api.app.state.jobs.lookup(jid).done.wait(45), "job timeout"
    path = "/v1/jobs/" + jid
    current = api.get(path).json()
    assert current["done"]
    stream = api.get(path + "/events")
    assert stream.headers["content-type"].startswith("text/event-stream")
    events = [
        json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")
    ]
    assert [row["seq"] for row in events] == list(range(1, current["seq"] + 1))
    assert events[-1] == current
    resumed = api.get(path + "/events", headers={"Last-Event-ID": str(current["seq"] - 1)})
    assert resumed.text.count("data: ") == 1 and SECRET not in stream.text
    return current


def test_session_checks_and_body_limits(tmp_path):
    with TestClient(create_app(tmp_path), base_url=BASE) as c:
        assert c.get("/v1/session").status_code == 403
        assert c.get("/", headers={"Host": "not-local.invalid"}).status_code == 403
        assert c.get("/", headers={"Origin": "https://unrelated.invalid"}).status_code == 403
        assert c.get("/", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert c.get("/", headers={"Origin": "null"}).status_code == 403
        assert c.get("/").status_code == 200
        assert c.post("/v1/sample").status_code == 403
        session = connect(c)
        assert session["projects"] == [] and not session["has_key"]
        assert c.get("/app.js").status_code == 200
        assert c.get("/openapi.json").status_code == 404
        assert c.get("/v1/session").headers["cache-control"] == "no-store"
        assert c.get("/v1/projects/not-a-registered-asset/media").status_code == 404
        assert c.get("/%2e%2e%2fpyproject.toml").status_code == 404
        assert (
            c.post("/v1/projects", headers={"content-length": str(MAX_UPLOAD + 1)}).status_code
            == 413
        )
        assert c.post("/v1/projects", content=b"").status_code == 422
        assert c.post("/v1/projects", content=b"not a video").status_code == 422
        assert c.post("/v1/projects", json={"path": str(SOURCE)}).status_code == 415
        assert c.post("/v1/sample", json={"x": "a" * 66000}).status_code == 413
        assert (
            c.post("/v1/sample", headers={"Origin": "https://unrelated.invalid"}).status_code == 403
        )
        malformed = c.post("/v1/projects/none/jobs", json={"api_key": SECRET})
        assert malformed.status_code == 422 and SECRET not in malformed.text
        assert c.get("/v1/session").json()["projects"] == []


def test_real_sample_range_seek_stale_undo_export_delete(api, tmp_path):
    original = digest(SOURCE)
    sample = api.post("/v1/sample").json()
    path = "/v1/projects/" + sample["project_id"]
    assert sample["pair"]["offset_ms"] == 2000
    assert [a["outcome_ms"] for a in sample["attempts"]] == [10000, 28000]
    assert all(a["score"] is None for a in sample["attempts"])
    assert api.post(path + "/plan", json=PLAN).status_code == 422
    replay = api.get(path + "/review").json()
    # Free disk space is a live observation, not immutable review data.
    for view in (sample, replay):
        assert view["probe"].pop("available_bytes") > 0
    assert replay == sample
    player = api.get(sample["media_url"], headers={"Range": "bytes=8-22"})
    assert player.status_code == 206 and player.content == SOURCE.read_bytes()[8:23]
    assert player.headers["content-range"].startswith("bytes 8-22/")
    assert api.get(sample["thumbnail_url"] + "?timestamp_ms=10000").content.startswith(b"\xff\xd8")
    assert api.get(sample["thumbnail_url"] + "?timestamp_ms=36000").status_code == 422

    edit = {"revision": sample["revision"], "edit": {"op": "move_anchor", "id": "a", "at_ms": 7000}}
    edited = api.patch(path + "/review", json=edit).json()
    assert edited["attempts"][0]["anchor_ms"] == 7000
    assert api.patch(path + "/review", json=edit).status_code == 409
    restored = api.patch(
        path + "/review", json={"revision": edited["revision"], "edit": {"op": "undo"}}
    ).json()
    assert (
        restored["attempts"][0]["anchor_ms"] == 8000
        and restored["revision"] == sample["revision"] + 2
    )
    clips = [{"file": o["file"], "range_ms": o["range_ms"]} for o in restored["outputs"]]
    options = {
        "demo": True,
        "evidence": True,
        "archive": True,
        "previewed": True,
        "evidence_approved": True,
        "ranges": clips,
        "revision": restored["revision"],
    }
    for invalid in (
        {"revision": sample["revision"]},
        {"ranges": []},
        {"evidence_approved": False},
        {"previewed": False},
    ):
        assert api.post(path + "/exports", json={**options, **invalid}).status_code == 409
    result = final(api, api.post(path + "/exports", json=options))
    assert result["status"] == "complete", result
    saved = tmp_path / "my-downloads"
    for item in result["files"]:
        data = api.get(item["url"])
        assert data.status_code == 200 and "attachment" in data.headers["content-disposition"]
        assert SECRET.encode() not in data.content and str(tmp_path).encode() not in data.content
        dest = saved / item["file"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data.content)
    with ZipFile(saved / "takefork-handoff.zip") as packet:
        assert set(packet.namelist()) == {
            "demo.mp4",
            "evidence/attempt-a.mp4",
            "report.md",
            "manifest.json",
        }
        assert all(packet.read(name) == (saved / name).read_bytes() for name in packet.namelist())
        assert packet.testzip() is None
    assert media.probe(saved / "demo.mp4")["duration_ms"] == 14000
    assert media.probe(saved / "evidence/attempt-a.mp4")["duration_ms"] == 10000
    assert "evidence/attempt-a.mp4" in (saved / "report.md").read_text()
    assert api.request("DELETE", path, json={"confirm": False}).status_code == 409
    assert api.request("DELETE", path, json={"confirm": True}).status_code == 200
    assert api.get(path + "/review").status_code == 404
    assert api.get(result["files"][0]["url"]).status_code == 404
    assert (saved / "manifest.json").exists() and digest(SOURCE) == original


def test_zip_only_contains_chosen_files_and_can_fail_without_losing_exports(api, tmp_path):
    sample = api.post("/v1/sample").json()
    path = "/v1/projects/" + sample["project_id"]
    chosen = [
        {"file": o["file"], "range_ms": o["range_ms"]}
        for o in sample["outputs"]
        if o["file"] == "demo.mp4"
    ]
    data = {
        "demo": True,
        "evidence": False,
        "report": False,
        "archive": True,
        "previewed": True,
        "ranges": chosen,
        "revision": sample["revision"],
    }
    result = final(api, api.post(path + "/exports", json=data))
    assert result["status"] == "complete"
    urls = {item["file"]: item["url"] for item in result["files"]}
    assert urls.keys() == {"takefork-handoff.zip", "demo.mp4", "manifest.json"}
    out = tmp_path / "subset.zip"
    out.write_bytes(api.get(urls["takefork-handoff.zip"]).content)
    with ZipFile(out) as packet:
        assert packet.namelist() == ["demo.mp4", "manifest.json"]
        manifest = json.loads(packet.read("manifest.json"))
        assert [entry["file"] for entry in manifest["outputs"]] == ["demo.mp4"]

    with patch("takefork.api.jobs.ZipFile", side_effect=OSError("synthetic disk failure")):
        result = final(api, api.post(path + "/exports", json=data))
    assert result["status"] == "complete" and "individual" in result["notice"]
    assert [item["file"] for item in result["files"]] == ["demo.mp4", "manifest.json"]
    assert all(api.get(item["url"]).status_code == 200 for item in result["files"])


def test_trusted_cli_source_is_read_only_and_can_be_relinked(tmp_path):
    ws = Workspace(tmp_path / "workspace")
    first = tmp_path / "Personal video Å.mp4"
    second = tmp_path / "renamed.mp4"
    shutil.copyfile(SOURCE, first)
    pid = ws.register(first, "mine")["id"]
    with TestClient(create_app(workspace=ws, project_id=pid), base_url=BASE) as c:
        assert connect(c)["project_id"] == pid
        path = "/v1/projects/" + pid
        assert str(first) not in c.get(path + "/review").text
        first.rename(second)
        first.write_bytes(b"different")
        assert c.get(path + "/review").status_code == 409
        with pytest.raises(ValueError):
            ws.relink("mine", first)
        ws.relink("mine", second)
        assert c.get(path + "/review").status_code == 200
        assert c.request("DELETE", path, json={"confirm": True}).status_code == 200
        assert first.read_bytes() == b"different" and digest(second) == digest(SOURCE)


def test_browser_plan_consent_cache_exclusions_and_secret_lifetime(
    api, tmp_path, monkeypatch, caplog
):
    calls = []
    original = providers.run_plan

    def send(request):
        assert request.headers["x-goog-api-key"] == SECRET
        assert SECRET not in request.url.path and SECRET.encode() not in request.content
        data = json.loads(request.content)
        inputs = data["input"]
        for i in range(1, len(inputs), 2):
            ts = int(inputs[i]["text"].split()[-2])
            assert base64.b64decode(inputs[i + 1]["data"]) == allowed[ts]
        calls.append(len(inputs))
        answers = {name: {"type": "noul", "noul": 0.03} for name in data["questions"]}
        return httpx.Response(200, json={"answers": answers, "usage": {"total_input_tokens": 41}})

    def fake_transport(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(send), **kwargs)

    monkeypatch.setattr(providers, "run_plan", fake_transport)
    path = upload(api)
    p = api.post(path + "/plan", json={**PLAN, "max_requests": 1}).json()
    plan = api.post(path + "/plan", json=PLAN).json()
    assert p["plan_hash"] != plan["plan_hash"]
    assert api.get(p["frames"][0]["url"]).status_code == 409
    assert str(tmp_path) not in json.dumps(plan)
    allowed = {}
    for f in plan["frames"]:
        assert any(start <= f["timestamp_ms"] < end for start, end in PLAN["included"])
        allowed[f["timestamp_ms"]] = api.get(f["url"]).content
        assert allowed[f["timestamp_ms"]].startswith(b"\xff\xd8")
    assert allowed
    approval = {"approved": True, "plan_hash": plan["plan_hash"]}
    for changed in ({"approved": False}, {"plan_hash": p["plan_hash"]}):
        assert (
            api.post(path + "/jobs", json={**approval, "api_key": SECRET, **changed}).status_code
            == 409
        )
    assert calls == []
    result = final(api, api.post(path + "/jobs", json={**approval, "api_key": SECRET}))
    assert result["status"] == "complete" and calls, result
    assert result["usage"]["requests"] == len(calls)
    assert result["usage"]["total_input_tokens"] == len(calls) * 41
    review = api.get(path + "/review").json()
    assert review["origin"] == "live" and not review["attempts"] and review["observations"]
    assert all(o["timestamp_ms"] in allowed for o in review["observations"])
    assert SECRET not in caplog.text and SECRET not in json.dumps(review)
    before = len(calls)
    again = final(api, api.post(path + "/jobs", json=approval))
    assert again["status"] == "complete" and len(calls) == before
    assert not api.get("/v1/session").json()["has_key"]
    assert all(SECRET.encode() not in f.read_bytes() for f in tmp_path.rglob("*") if f.is_file())
    bad_edit = {"op": "add", "start_ms": 11000, "end_ms": 27000}
    revision = api.get(path + "/review").json()["revision"]
    assert (
        api.patch(path + "/review", json={"revision": revision, "edit": bad_edit}).status_code
        == 422
    )


def test_keyless_manual_recovery_and_deletion(api):
    path = upload(api)
    plan = api.post(path + "/plan", json=PLAN).json()
    result = final(
        api, api.post(path + "/jobs", json={"approved": True, "plan_hash": plan["plan_hash"]})
    )
    assert result["status"] == "blocked" and result["usage"]["requests"] == 0
    old = api.get(path + "/review").json()
    assert not old["attempts"] and not old["observations"]
    one = api.patch(
        path + "/review",
        json={
            "revision": old["revision"],
            "edit": {"op": "add", "start_ms": 7000, "end_ms": 11800},
        },
    ).json()
    attempt = one["attempts"][0]
    manual = api.patch(
        path + "/review",
        json={"revision": one["revision"], "edit": {"op": "use_for_demo", "id": attempt["id"]}},
    ).json()
    assert manual["outputs"] == [
        {"file": "demo.mp4", "source": attempt["id"], "range_ms": [7000, 11800]}
    ]
    managed = api.app.state.workspace.folder(manual["id"])
    assert managed.is_dir()
    assert api.request("DELETE", path, json={"confirm": True}).status_code == 200
    assert not managed.exists() and not list(api.app.state.workspace.temp.iterdir())


def test_job_cancel_while_transport_is_in_flight_ignores_late_answers(api, monkeypatch):
    active, release = threading.Event(), threading.Event()
    original = providers.run_plan

    def send(req):
        active.set()
        assert release.wait(timeout=8)
        data = json.loads(req.content)
        answers = {name: {"type": "noul", "noul": 1.0} for name in data["questions"]}
        return httpx.Response(200, json={"answers": answers})

    def slow(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(send), **kwargs)

    monkeypatch.setattr(providers, "run_plan", slow)
    path = upload(api)
    plan = api.post(path + "/plan", json=PLAN).json()
    approved = {"approved": True, "plan_hash": plan["plan_hash"], "api_key": SECRET}
    started = api.post(path + "/jobs", json=approved)
    ctrl = "/v1/jobs/" + started.json()["job_id"] + "/control"
    try:
        assert active.wait(timeout=8)
        assert api.post(path + "/jobs", json=approved).status_code == 409
        assert api.post(path + "/plan", json=PLAN).status_code == 409
        assert api.post(ctrl, json={"action": "pause"}).json()["status"] == "pausing"
        assert api.post(ctrl, json={"action": "resume"}).json()["status"] == "running"
        assert api.post(ctrl, json={"action": "cancel"}).json()["status"] == "cancelling"
    finally:
        release.set()
    assert final(api, started)["status"] == "cancelled"
    assert api.get(path + "/review").json()["observations"] == []
    assert api.get(plan["frames"][0]["url"]).status_code == 409
    assert api.post(ctrl, json={"action": "resume"}).status_code == 409
