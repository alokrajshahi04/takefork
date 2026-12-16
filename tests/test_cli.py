"""Exercise the documented CLI against a real checkout, never paid services."""

import json
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from takefork.api.runtime import SAMPLE, Workspace, digest
from takefork.cli import app

SOURCE = SAMPLE / "source.mp4"
ANALYSE = [
    "analyse",
    str(SOURCE),
    "--project",
    "trial",
    "--task",
    "Join the waitlist",
    "--success",
    "Confirmation of joining",
    "--include",
    "7s:12s",
]


@pytest.fixture
def cli(monkeypatch, tmp_path):
    monkeypatch.setenv("TAKEFORK_HOME", str(tmp_path / "private"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def no_http(*args, **kwargs):
        pytest.fail("CLI contacted the provider in an offline test")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_http)
    runner = CliRunner()

    def run(*args, status=0):
        result = runner.invoke(app, list(args))
        assert result.exit_code == status, (result.stdout, result.stderr, result.exception)
        return result

    return run


def test_doctor_and_checkout_launch_without_node_or_key(cli, monkeypatch):
    result = cli("doctor")
    assert "review UI: ready" in result.stdout and "optional for offline use" in result.stdout
    monkeypatch.setenv("GEMINI_API_KEY", "sensitive-CLI-placeholder")
    report = cli("doctor")
    assert (
        "present (not tested)" in report.stdout and "sensitive-CLI-placeholder" not in report.output
    )
    monkeypatch.setattr("takefork.cli.shutil.which", lambda name: None)
    assert "missing" in cli("doctor", status=3).stdout


def test_sample_query_and_render_approval(cli, tmp_path):
    sha = digest(SOURCE)
    assert "hand-labeled" in cli("sample", "--project", "sample").stdout
    where = "error >= 0.85 AND waiting < 0.30"
    query = (
        "query",
        "sample",
        "--where",
        where,
        "--before",
        "5s",
        "--after",
        "3s",
        "--format",
        "json",
    )
    first = cli(*query)
    assert first.stderr == ""
    assert first.stdout == cli(*query).stdout
    result = json.loads(first.stdout)
    assert result[0]["start_ms"] == 5000 and result[0]["matches"][0]["timestamp_ms"] == 10000
    assert (
        json.loads(cli("query", "sample", "--where", "success > 0.95 AND success < 0.05").stdout)
        == []
    )
    cli("query", "sample", "--where", "error >= 0.9; DELETE FROM projects", status=2)
    cli("query", "sample", "--where", "not_scored >= 0.9", status=2)
    cli("query", "sample", "--where", where, "--before", "-1s", status=2)
    out = tmp_path / "private proof"
    command = ("export", "sample", "--demo", "--evidence", "--report", "--out", str(out))
    assert "Not exported" in cli(*command, status=5).stderr
    assert "Evidence requires" in cli(*command, "--confirm", status=5).stderr
    assert not out.exists()
    result = cli(*command, "--confirm", "--approve-evidence")
    assert "evidence/attempt-a.mp4: [3000, 13000)" in result.stderr
    manifest = json.loads(result.stdout)
    assert manifest == json.loads((out / "manifest.json").read_text())
    assert manifest["origin"] == "sample_hand_labeled"
    assert {o["file"] for o in manifest["outputs"]} == {"demo.mp4", "evidence/attempt-a.mp4"}
    before = digest(out / "demo.mp4")
    cli(*command, "--confirm", "--approve-evidence", status=6)
    assert digest(out / "demo.mp4") == before and digest(SOURCE) == sha


def test_preflight_contact_sheet_approval_pinning_and_no_key(cli, tmp_path):
    preview = tmp_path / "frames"
    path = Path(__file__).resolve().parents[1] / "examples" / "checks.yaml"
    cfg = (*ANALYSE, "--max-requests", "12", "--detectors", str(path))
    response = cli(*cfg, "--plan-only", "--preview-dir", str(preview), "--json")
    plan = json.loads(response.stdout)
    assert "confirmation_visible" in plan["detectors"]
    assert len(list(preview.glob("*.jpg"))) == len(plan["frames"]) > 0
    assert all(7000 <= f["timestamp_ms"] < 12000 for f in plan["frames"])
    assert "Before you send" in (preview / "index.html").read_text()
    assert plan["plan_hash"][:12] in response.stderr
    cli(*cfg, "--allow-send", "--approve-plan", "0" * 64, status=5)
    cli(*ANALYSE, "--allow-send", status=2)
    cli(*cfg, "--allow-send", "--plan-only", status=2)
    assert "No frames sent." in cli(*cfg, status=2).stderr
    result = cli(*cfg, "--allow-send", "--approve-plan", plan["plan_hash"], "--json", status=3)
    payload = json.loads(result.stdout)
    assert payload["origin"] == "live" and payload["status"] == "blocked"
    assert payload["errors"][0]["code"] == "missing_key"
    assert payload["usage"]["requests"] == 0 and payload["observations"] == []
    assert payload["unscanned"] == [[7000, 12000]]
    assert payload["review"]["attempts"] == []
    cli("export", "trial", "--demo", "--out", str(tmp_path / "no-output"), "--confirm", status=5)


def test_review_listener_loopback_and_project_selection(cli, monkeypatch):
    import uvicorn

    cli("sample", "--project", "first")
    calls = []

    def capture(server, sockets):
        assert len(sockets) == 1
        host, port = sockets[0].getsockname()
        assert host == "127.0.0.1" and port > 0
        assert server.config.proxy_headers is False and server.config.access_log is False
        assert server.config.app.state.workspace.resolve("first")["origin"] == "sample_hand_labeled"
        calls.append(port)

    monkeypatch.setattr(uvicorn.Server, "run", capture)
    result = cli("review", "first", "--no-browser")
    assert f"http://127.0.0.1:{calls[0]}/" in result.stdout
    cli("review", "does-not-exist", "--no-browser", status=2)
    assert len(calls) == 1


def test_manual_project_scope_and_reopen_are_consistent(cli):
    ws = Workspace()
    p = ws.register(SOURCE, "manual")
    scoped = ws.edit(
        p["id"],
        0,
        {
            "op": "scope",
            "task": "Join",
            "success": "Joined!",
            "included": [[0, 14000], [18000, 32000]],
        },
    )
    first = ws.edit(p["id"], scoped["revision"], {"op": "add", "start_ms": 1100, "end_ms": 12500})
    ws.close()
    again = Workspace()
    assert again.resolve("manual")["review"]["attempts"] == first["attempts"]
    assert again.resolve("manual")["review"]["included"] == [[0, 14000], [18000, 32000]]
    again.close()


def test_tool_subprocesses_never_inherit_provider_keys(cli, monkeypatch):
    import os
    import subprocess

    from takefork.cli import _open_browser

    monkeypatch.setenv("GEMINI_API_KEY", "private-key-sentinel")
    monkeypatch.setenv("GOOGLE_API_KEY", "different-private-key")
    seen = []

    def capture(args, **kwargs):
        assert "GEMINI_API_KEY" not in kwargs["env"]
        assert "GOOGLE_API_KEY" not in kwargs["env"]
        assert all("private-key" not in arg for arg in args)
        seen.append(args[0])
        return subprocess.CompletedProcess(args, 0, b"libx264 ")

    monkeypatch.setattr("takefork.cli.subprocess.run", capture)
    cli("doctor")
    _open_browser("http://127.0.0.1:7920/")
    assert len(seen) == 3
    assert os.environ["GEMINI_API_KEY"] == "private-key-sentinel"
