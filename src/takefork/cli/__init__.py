"""TakeFork CLI. All progress goes to stderr; --json and query produce clean stdout."""

from __future__ import annotations

import contextlib
import html
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import typer
import uvicorn

from takefork import __version__, media, providers
from takefork.api import create_app
from takefork.api.jobs import live_analysis
from takefork.api.runtime import (
    SAMPLE,
    UI,
    Conflict,
    Workspace,
    digest,
    selected_outputs,
    spans,
)
from takefork.core import RevisionConflict, parse_duration
from takefork.core import query as filter_rows

app = typer.Typer(
    name="takefork",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
    help="Compare retries in one local recording. Save a silent demo and bug evidence.",
)


def _err(msg: str) -> None:
    typer.echo(msg, err=True)


def _die(message: str, code: int = 2) -> None:
    _err(message)
    raise typer.Exit(code)


def _emit(data: Any) -> None:
    typer.echo(json.dumps(data, ensure_ascii=True, separators=(",", ":"), allow_nan=False))


@contextlib.contextmanager
def workspace(*, render: bool = False) -> Iterator[Workspace]:
    ws = None
    try:
        ws = Workspace()
        yield ws
    except (RevisionConflict, Conflict) as exc:
        _die(str(exc), 5)
    except KeyError:
        _die(
            "Project not found. Run takefork sample --project sample or choose your existing project."
        )
    except (media.MediaError, providers.ProviderError) as exc:
        if "Install FFmpeg" in str(exc):
            _die(str(exc), 3)
        _die(str(exc), 6 if render else 2)
    except (OSError, subprocess.SubprocessError):
        _die(
            "Cannot access local files or start a dependency. Check permissions and available disk.",
            6 if render else 3,
        )
    except ValueError as exc:
        _die(str(exc))
    finally:
        if ws:
            ws.close()


@app.command()
def doctor() -> None:
    """Check local executables, package assets and optional key presence without a network call."""
    unavailable = False
    typer.echo(f"TakeFork {__version__} | Python {sys.version.split()[0]}")
    for command in ("ffmpeg", "ffprobe"):
        ok = False
        if shutil.which(command):
            try:
                cmd = (
                    [command, "-hide_banner", "-encoders"]
                    if command == "ffmpeg"
                    else [command, "-version"]
                )
                run = subprocess.run(
                    cmd,
                    check=False,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    env=media.local_tool_env(),
                )
                ok = not run.returncode and (command != "ffmpeg" or b"libx264 " in run.stdout)
            except (OSError, subprocess.SubprocessError):
                pass
        unavailable |= not ok
        typer.echo(
            f"{command}: {'ready' if ok else 'missing or incompatible (requires FFmpeg with libx264)'}"
        )
    for label, files in [
        (
            "staged sample",
            [SAMPLE / "source.mp4", SAMPLE / "manifest.json", SAMPLE / "observations.json"],
        ),
        ("review UI", [UI / "index.html", UI / "app.js", UI / "app.css"]),
    ]:
        ok = all(asset.is_file() for asset in files)
        unavailable |= not ok
        typer.echo(f"{label}: {'ready' if ok else 'missing; reinstall from a complete checkout'}")
    typer.echo(
        "GEMINI_API_KEY: "
        + (
            "present (not tested)"
            if os.getenv("GEMINI_API_KEY")
            else "not set (optional for offline use)"
        )
    )
    if unavailable:
        raise typer.Exit(3)


@app.command()
def sample(
    project: str = typer.Option("sample", "--project", "-p", help="Local project name."),
) -> None:
    """Open the hand-labeled sample without a key, upload, or simulated inference."""
    with workspace() as ws:
        p = ws.sample(project)
        typer.echo(
            f"Offline sample • {p['title']} • {p['probe']['duration_ms'] / 1000:g}s • hand-labeled replay"
        )
        typer.echo(f"Next: takefork review {p['title']}")


def _open_browser(url: str) -> None:
    # webbrowser.open can spawn a new browser. Don't let it inherit provider
    # keys, and don't temporarily mutate the running server's environment.
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            [sys.executable, "-I", "-m", "webbrowser", "-t", url],
            env=media.local_tool_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=20,
        )


@app.command()
def review(
    project: str | None = typer.Argument(None, help="Project name; omit to show the start screen."),
    port: int = typer.Option(
        0, "--port", min=0, max=65535, help="Local port. 0 selects an available port."
    ),
    browser: bool = typer.Option(
        True, "--browser/--no-browser", help="Automatically open the local review tab."
    ),
) -> None:
    """Serve the bundled interface on an IPv4 loopback socket. Stop with Ctrl+C."""
    with workspace() as ws:
        active = None
        if project:
            active = ws.resolve(project)
            ws.source(active, strict=True)
        if not (UI / "index.html").is_file():
            _die("Review bundle missing. From the checkout build apps/review and reinstall.", 3)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", port))
            port = sock.getsockname()[1]
            sock.listen(64)
            local = create_app(workspace=ws, port=port, project_id=active["id"] if active else None)
            config = uvicorn.Config(
                local,
                proxy_headers=False,
                access_log=False,
                log_level="warning",
                ws="none",
                limit_concurrency=64,
                timeout_keep_alive=5,
            )
            url = f"http://127.0.0.1:{port}/"
            typer.echo(f"TakeFork review: {url}  (Ctrl+C to stop)")
            if browser:
                timer = threading.Timer(0.4, _open_browser, args=(url,))
                timer.daemon = True
                timer.start()
            uvicorn.Server(config).run(sockets=[sock])


@app.command()
def relink(project: str, source: Path) -> None:
    """Restore a missing local source only if its SHA-256 digest matches the original."""
    with workspace() as ws:
        ws.relink(project, source)
        typer.echo("Source relinked. Verified the original SHA-256 hash.")


def _intervals(values: list[str] | None, duration: int) -> list[list[int]]:
    if not values:
        return [[0, duration]]
    out = []
    for value in values:
        if value.count(":") != 1:
            _die("Use --include 0s:10s, repeated for each included interval.")
        start, end = value.split(":")
        out.append([parse_duration(start), parse_duration(end)])
    return spans(out, duration)


def _preview_frames(ws: Workspace, pid: str, plan: dict, directory: Path) -> None:
    """Optional local, self-contained contact sheet before consent. Never overwrite files."""
    if directory.exists():
        raise Conflict("Choose a new, empty preview destination.")
    directory.mkdir(mode=0o700, parents=True)
    items = []
    for i, frame in enumerate(plan["frames"]):
        name = f"{i:05d}.jpg"
        (directory / name).write_bytes(ws.frame(pid, plan["plan_hash"], i))
        role = "possible refinement" if frame["refinement"] else "base"
        items.append(
            f'<figure><img width="420" alt="Selected local frame" src="{name}"><figcaption>{frame["timestamp_ms"]} ms · {role}</figcaption></figure>'
        )
    (directory / "index.html").write_text(
        '<!doctype html><meta charset="utf-8"><title>TakeFork local frame preview</title>'
        "<h1>Before you send</h1><p>Local preview only. This directory contains private images. Delete it when done.</p>"
        "<p>" + html.escape(plan["disclosure"]) + "</p>" + "".join(items),
        encoding="utf-8",
    )
    _err("Frame preview written locally. Open index.html there before approving.")


@app.command()
def analyse(
    recording: Path,
    project: str = typer.Option(..., "--project", "-p"),
    task: str = typer.Option(..., "--task"),
    success: str = typer.Option(..., "--success"),
    max_requests: int | None = typer.Option(None, "--max-requests", min=1, max=60),
    allow_send: bool = typer.Option(
        False, "--allow-send", help="Approve Google processing of this explicit scope."
    ),
    approve_plan: str | None = typer.Option(
        None,
        "--approve-plan",
        help="Require this exact preflight hash, in addition to explicit send approval.",
    ),
    detectors: Path | None = typer.Option(None, "--detectors", help="Optional detector YAML."),
    include: list[str] | None = typer.Option(
        None, "--include", help="Only this range, e.g. 1s:15s. Repeat to omit gaps."
    ),
    resume: bool = typer.Option(
        False, "--resume", help="Use a matching interrupted run's remaining budget."
    ),
    preview_dir: Path | None = typer.Option(
        None, "--preview-dir", help="Write a private contact sheet to a new directory."
    ),
    plan_only: bool = typer.Option(
        False, "--plan-only", help="Inspect a plan locally and exit without sending."
    ),
    as_json: bool = typer.Option(False, "--json", help="Return structured results on stdout."),
) -> None:
    """Analyse an authorized file with Gemini. All sampling happens locally before consent."""
    if allow_send and max_requests is None:
        _die("Unattended analysis requires both --allow-send and --max-requests.")
    if plan_only and allow_send:
        _die("--plan-only cannot be combined with --allow-send.")
    with workspace() as ws:
        checks = providers.load_detectors(detectors) if detectors else None
        try:
            p = ws.resolve(project)
        except KeyError:
            if resume:
                _die("No previous run to resume.")
            p = ws.register(recording, project)
        else:
            if p["origin"] == "sample_hand_labeled" or digest(recording) != p["probe"]["sha256"]:
                raise Conflict(
                    "This name is already used. Choose a new --project for a different source."
                )
        selections = _intervals(include, p["probe"]["duration_ms"])
        plan = ws.plan(
            p["id"],
            task=task,
            success=success,
            detectors=checks,
            included=selections,
            max_requests=max_requests or 60,
        )
        _err(f"Local plan {plan['plan_hash'][:12]} • {plan['model']} • silent images only")
        _err(plan["disclosure"])
        _err(f"Task: {plan['task']}\nSuccess cue: {plan['success']}")
        _err(
            f"Included half-open ms: {plan['included']}\nUnscanned at this budget: {plan['unscanned']}"
        )
        _err(
            f"{plan['planned_requests']} planned requests; up to {plan['refinement_reserve']} held for refinement. "
            f"Hard ceiling including retries: {plan['max_requests']}."
        )
        _err("Checks: " + json.dumps(plan["detectors"], ensure_ascii=True))
        _err("Google terms: " + plan["terms"])

        if approve_plan and approve_plan != plan["plan_hash"]:
            raise Conflict("The preflight hash changed. Review the new plan before sending.")
        if preview_dir:
            _preview_frames(ws, p["id"], plan, preview_dir)
        else:
            _err(
                "To inspect outgoing frames first, use --preview-dir NEW_DIRECTORY or the local review UI."
            )
        if plan_only:
            if as_json:
                _emit(
                    {
                        **plan,
                        "frames": [
                            {k: v for k, v in f.items() if k != "url"} for f in plan["frames"]
                        ],
                    }
                )
            return
        if not allow_send:
            if not sys.stdin.isatty():
                _die(
                    "No frames sent. Unattended analysis requires --allow-send and --max-requests."
                )
            if not typer.confirm(
                "Send the reviewed frames and checks to Google?", default=False, err=True
            ):
                _err("No frames sent. You can continue locally in takefork review.")
                return

        def progress(item: dict) -> None:
            _err(
                f"{item.get('stage', 'scan')}: {item.get('processed', 0)} processed, {item.get('remaining', 0)} remaining. Calls: {item.get('calls', 0)}"
            )

        result = live_analysis(ws, p["id"], plan["plan_hash"], resume=resume, progress=progress)
        latest = ws.get(p["id"])
        summary = {
            k: latest[k]
            for k in (
                "origin",
                "run_id",
                "status",
                "usage",
                "errors",
                "unscanned",
                "observations",
                "review",
            )
        }
        summary["plan_hash"] = plan["plan_hash"]
        summary["model"] = result.get("model")
        if as_json:
            _emit(summary)
        else:
            typer.echo(
                f"{result['status']} • {len(result['observations'])} observations • {result['calls']} requests"
            )
            typer.echo(
                "Input tokens: "
                + (str(result["tokens"]) if result["tokens"] is not None else "usage unavailable")
            )
            typer.echo(f"Review: takefork review {project}")
        for error in result["errors"]:
            _err(error["message"])
        if result["status"] == "blocked" and any(
            e.get("code") in {"missing_key", "invalid_key", "unauthorized", "forbidden"}
            for e in result["errors"]
        ):
            raise typer.Exit(3)
        if result["status"] != "complete":
            raise typer.Exit(4)
        if not latest["review"]["outputs"]:
            raise typer.Exit(5)


@app.command("query")
def query_cli(
    project: str,
    where: str = typer.Option(..., "--where"),
    before: str = typer.Option("0s", "--before"),
    after: str = typer.Option("0s", "--after"),
    format_: str = typer.Option("json", "--format", help="json or text"),
) -> None:
    """Filter stored observations at the same PTS, entirely offline."""
    if format_ not in {"json", "text"}:
        _die("Use --format json or --format text.")
    with workspace() as ws:
        p = ws.resolve(project)
        ws.source(p, strict=True)
        items = filter_rows(
            p["observations"],
            where,
            duration_ms=p["probe"]["duration_ms"],
            included=p["review"]["included"],
            before_ms=parse_duration(before),
            after_ms=parse_duration(after),
            run_id=p["run_id"],
        )
        if format_ == "json":
            _emit(items)
        else:
            for item in items:
                typer.echo(
                    f"{item['start_ms']}–{item['end_ms']} ms • {len(item['matches'])} matching frames"
                )


@app.command()
def export(
    project: str,
    out: Path = typer.Option(..., "--out", help="Local destination. Files are never overwritten."),
    demo: bool = typer.Option(False, "--demo"),
    evidence: bool = typer.Option(False, "--evidence"),
    report: bool = typer.Option(False, "--report"),
    include_report_text: bool = typer.Option(
        False,
        "--include-report-text",
        help="Include task and success cue in the shareable Markdown report.",
    ),
    confirm: bool = typer.Option(
        False, "--confirm", help="I reviewed the source ranges and approve this export."
    ),
    approve_evidence: bool = typer.Option(
        False, "--approve-evidence", help="I previewed the evidence and approve exporting it."
    ),
) -> None:
    """Render silent clips and a manifest from the selected revision."""
    with workspace(render=True) as ws:
        p = ws.resolve(project)
        review = p["review"]
        selected = selected_outputs(review, demo, evidence)
        _err(f"Review revision {review['revision']} • {p['origin']} • silent MP4s")
        for item in selected:
            _err(f"{item['file']}: [{item['range_ms'][0]}, {item['range_ms'][1]}) ms")
        _err(
            "Clips and reports may expose personal information. Inspect them locally before sharing."
        )
        if not confirm and (
            not sys.stdin.isatty()
            or not typer.confirm(
                "Have you previewed and approved these source ranges?", default=False, err=True
            )
        ):
            _die(
                "Not exported. Preview in takefork review, then explicitly approve with --confirm.",
                5,
            )
        if (
            evidence
            and not approve_evidence
            and (
                not sys.stdin.isatty()
                or not typer.confirm("Also export the previewed evidence?", default=False, err=True)
            )
        ):
            _die(
                "Evidence requires explicit permission. Inspect it first, then use --approve-evidence.",
                5,
            )
        manifest = ws.export(
            p["id"],
            out,
            review["revision"],
            demo=demo,
            evidence=evidence,
            report=report,
            previewed=True,
            evidence_approved=evidence,
            ranges=selected,
            share_text=include_report_text,
        )
        _emit(manifest)
