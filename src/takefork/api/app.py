"""A short-lived, loopback-only application. No open-path or remote-URL endpoints."""

from __future__ import annotations

import hmac
import os
import re
import secrets
import shutil
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import unquote

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from starlette.concurrency import run_in_threadpool

from takefork import media, providers
from takefork.core import RevisionConflict

from .jobs import Jobs
from .runtime import MAX_UPLOAD, RESERVE, UI, Conflict, Json, Workspace

MAX_JSON = 64 * 1024
HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "connect-src 'self'; media-src 'self' blob:; img-src 'self' data: blob:; "
        "font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PlanRequest(Strict):
    task: Annotated[str, Field(min_length=1, max_length=1000)]
    success: Annotated[str, Field(min_length=1, max_length=1000)]
    included: list[list[int]] | None = None
    max_requests: Annotated[int, Field(ge=1, le=60)] = 60
    detectors: dict[str, Any] | None = None


class Approval(Strict):
    plan_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    approved: bool
    api_key: SecretStr | None = None
    resume: bool = False


class Patch(Strict):
    revision: Annotated[int, Field(ge=0)]
    edit: dict[str, Any]


class ClipRange(Strict):
    file: str
    range_ms: Annotated[list[int], Field(min_length=2, max_length=2)]


class Export(Strict):
    revision: Annotated[int, Field(ge=0)]
    demo: bool
    evidence: bool
    report: bool = True
    archive: bool = False
    share_text: bool = False
    evidence_approved: bool = False
    previewed: bool = False
    ranges: list[ClipRange]


class Control(Strict):
    action: Literal["pause", "resume", "cancel"]


class Delete(Strict):
    confirm: bool


def error(code: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=code, headers=HEADERS)


def _equals(first: str | None, second: str) -> bool:
    return bool(first and first.isascii() and hmac.compare_digest(first, second))


def create_app(
    home: str | Path | None = None,
    *,
    project_id: str | None = None,
    port: int = 7920,
    workspace: Workspace | None = None,
) -> FastAPI:
    ws = workspace or Workspace(home)
    jobs = Jobs(ws)
    csrf = secrets.token_urlsafe(32)
    cookie = secrets.token_urlsafe(32)
    cookie_name = f"tf_{port}_{secrets.token_hex(5)}"
    host = f"127.0.0.1:{port}"
    origin = "http://" + host
    upload_slots = threading.BoundedSemaphore(2)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            await run_in_threadpool(jobs.close)
            ws.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.workspace = ws
    app.state.jobs = jobs

    @app.middleware("http")
    async def protect(request: Request, call_next):
        headers = request.headers
        if (
            headers.getlist("host") != [host]
            or (headers.getlist("origin") and headers.getlist("origin") != [origin])
            or headers.get("sec-fetch-site", "none") not in ("same-origin", "none")
        ):
            return error(403, "Open TakeFork in the local browser window it started.")
        if request.url.path != "/" and not _equals(request.cookies.get(cookie_name), cookie):
            return error(403, "Session expired. Reopen TakeFork from the local address.")
        if request.method not in ("GET", "HEAD"):
            if not _equals(headers.get("x-takefork-token"), csrf):
                return error(403, "Missing or invalid session token.")
            size = headers.get("content-length", "0")
            if not size.isdecimal() or len(size) > 12:
                return error(400, "Invalid request size.")
            is_upload = request.method == "POST" and request.url.path == "/v1/projects"
            if int(size) > (MAX_UPLOAD if is_upload else MAX_JSON):
                return error(413, "Recording exceeds 2 GiB." if is_upload else "Request too large.")
            if not is_upload:
                if "transfer-encoding" in headers:
                    return error(411, "Provide Content-Length for JSON requests.")
                if (
                    int(size) > 0
                    and headers.get("content-type", "").split(";")[0] != "application/json"
                ):
                    return error(415, "Use JSON for this request.")
        try:
            response = await call_next(request)
        except Exception:  # noqa: BLE001 - sanitize at the HTTP boundary
            # No request bodies (especially the in-memory token) or local paths
            # belong in error pages or traceback logs.
            return error(500, "Operation failed. Check the local source and available disk space.")
        response.headers.update(HEADERS)
        return response

    @app.exception_handler(RequestValidationError)
    @app.exception_handler(ValidationError)
    async def invalid_body(request: Request, exc: Exception):
        return error(422, "Invalid or unsupported request fields. Check values and ranges.")

    @app.exception_handler(ValueError)
    async def invalid(request: Request, exc: ValueError):
        if isinstance(exc, (Conflict, RevisionConflict)):
            return error(409, str(exc))
        if isinstance(exc, (media.MediaError, providers.ProviderError)):
            return error(422, str(exc))
        # The edit payload can contain arbitrary (even sensitive) strings.
        return error(422, "Check the selected attempt, markers, and included ranges.")

    @app.exception_handler(KeyError)
    async def missing(request: Request, exc: KeyError):
        return error(404, "Project or asset not found.")

    @app.get("/")
    def index() -> FileResponse:
        response = FileResponse(UI / "index.html")
        response.set_cookie(cookie_name, cookie, httponly=True, samesite="strict", path="/")
        return response

    @app.get("/v1/session")
    def session() -> Json:
        projects = ws.projects()
        active = project_id if project_id in {p["id"] for p in projects} else None
        return {
            "token": csrf,
            "project_id": active,
            "has_key": bool(os.getenv("GEMINI_API_KEY")),
            "projects": projects,
            "available_bytes": shutil.disk_usage(ws.home).free,
        }

    @app.post("/v1/sample")
    def sample() -> Json:
        return ws.review(ws.sample()["id"])

    @app.post("/v1/projects")
    async def upload(request: Request) -> Json:
        if request.headers.get("content-type", "").split(";")[0] not in (
            "video/mp4",
            "video/webm",
            "application/octet-stream",
            "",
        ):
            return error(415, "Select an MP4 or WebM recording.")  # type: ignore[return-value]
        if not upload_slots.acquire(blocking=False):
            raise Conflict("Two uploads are already running. Try again after one completes.")
        path = None
        try:
            ceiling = min(MAX_UPLOAD, shutil.disk_usage(ws.home).free - RESERVE)
            if int(request.headers.get("content-length", 0)) > ceiling:
                raise media.MediaError("Not enough disk space for this recording.")
            received = 0
            with tempfile.NamedTemporaryFile(dir=ws.temp, delete=False) as fp:
                path = Path(fp.name)
                async for body in request.stream():
                    received += len(body)
                    if received > ceiling or shutil.disk_usage(ws.home).free < len(body) + RESERVE:
                        raise media.MediaError("File exceeds the upload or free-space limit.")
                    await run_in_threadpool(fp.write, body)
            if not received:
                raise media.MediaError("Choose a non-empty MP4 or WebM recording.")
            # Browser-supplied labels are local display text, never a path.
            given = unquote(request.headers.get("x-takefork-filename", "")[:2048])
            label = re.split(r"[/\\]", given)[-1]
            label = re.sub(r"\.(mp4|webm)$", "", label, flags=re.IGNORECASE)
            title = re.sub(r"[^A-Za-z0-9_.-]+", "-", label).strip(".-_")[:96]
            p = await run_in_threadpool(ws.register, path, title=title or None, managed=True)
            return await run_in_threadpool(ws.review, p["id"])
        finally:
            if path:
                path.unlink(missing_ok=True)
            upload_slots.release()

    @app.get("/v1/projects/{pid}/review")
    def review(pid: str) -> Json:
        return ws.review(pid)

    @app.get("/v1/projects/{pid}/thumbnail")
    def thumbnail(pid: str, timestamp_ms: int = 0) -> Response:
        p = ws.get(pid)
        if not 0 <= timestamp_ms < p["probe"]["duration_ms"]:
            raise ValueError("Outside source.")
        with ws.decoder:
            return Response(media.preview(ws.source(p), timestamp_ms), media_type="image/jpeg")

    @app.api_route("/v1/projects/{pid}/media", methods=["GET", "HEAD"])
    def player(pid: str) -> FileResponse:
        return FileResponse(ws.player_path(pid), media_type="video/mp4")

    @app.post("/v1/projects/{pid}/plan")
    def plan(pid: str, data: PlanRequest) -> Json:
        with ws.lock:
            jobs.check_idle(pid)
            if len(jobs.busy) >= 2:
                raise Conflict("Two projects are already scanning. Try again shortly.")
            jobs.busy.add(pid)
        try:
            return ws.plan(pid, **data.model_dump())
        finally:
            with ws.lock:
                jobs.busy.discard(pid)

    @app.get("/v1/projects/{pid}/frames/{plan_hash}/{index}")
    def frame(pid: str, plan_hash: str, index: int) -> Response:
        if not re.fullmatch("[0-9a-f]{64}", plan_hash):
            raise KeyError()
        return Response(ws.frame(pid, plan_hash, index), media_type="image/jpeg")

    @app.post("/v1/projects/{pid}/jobs")
    def start_job(pid: str, data: Approval) -> Json:
        if not data.approved:
            raise Conflict("Approve the current plan before sending selected images to Google.")
        key = data.api_key.get_secret_value().strip() if data.api_key else None
        if key and (len(key) > 1024 or not key.isascii() or any(c.isspace() for c in key)):
            raise ValueError("Invalid key format.")
        with ws.lock:
            job = jobs.analyse(pid, data.plan_hash, key or None, data.resume)
        return {"job_id": job.id}

    @app.get("/v1/jobs/{jid}")
    def status(jid: str) -> Json:
        return jobs.lookup(jid).current()

    @app.get("/v1/jobs/{jid}/events")
    def events(jid: str, request: Request, after: int = 0) -> StreamingResponse:
        start = request.headers.get("last-event-id")
        sequence = int(start) if start and start.isdigit() and len(start) < 12 else after
        return StreamingResponse(
            jobs.lookup(jid).stream(sequence),
            media_type="text/event-stream",
            headers={"X-Accel-Buffering": "no"},
        )

    @app.post("/v1/jobs/{jid}/control")
    def control(jid: str, data: Control) -> Json:
        return jobs.lookup(jid).control(data.action)

    @app.patch("/v1/projects/{pid}/review")
    def edit(pid: str, data: Patch) -> Json:
        with ws.lock:
            jobs.check_idle(pid)
            return ws.edit(pid, data.revision, data.edit)

    @app.post("/v1/projects/{pid}/exports")
    def export(pid: str, data: Export) -> Json:
        with ws.lock:
            return {"job_id": jobs.export(pid, **data.model_dump()).id}

    @app.get("/v1/jobs/{jid}/download/{asset_id}")
    def download(jid: str, asset_id: str) -> FileResponse:
        asset = jobs.lookup(jid).files[asset_id]
        return FileResponse(asset, filename=asset.name, media_type="application/octet-stream")

    @app.delete("/v1/projects/{pid}")
    def remove(pid: str, data: Delete) -> Json:
        if not data.confirm:
            raise Conflict("Confirm deletion of the local working files.")
        jobs.delete(pid)
        return {"deleted": True}

    # Explicit allowlist. Never concatenate untrusted parameters into a path.
    assets = (
        {
            p.name: p
            for p in UI.iterdir()
            if p.is_file()
            and not p.is_symlink()
            and p.suffix in (".js", ".css", ".svg", ".woff2", ".txt", ".png")
        }
        if UI.is_dir()
        else {}
    )

    @app.get("/{name}")
    def asset(name: str) -> FileResponse:
        if name not in assets:
            raise HTTPException(404, "No such bundled asset.")
        return FileResponse(assets[name])

    return app
