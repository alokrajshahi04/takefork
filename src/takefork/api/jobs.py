"""Consent-bound job runner shared by Typer and the same-origin browser service."""

from __future__ import annotations

import json
import shutil
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from zipfile import ZIP_STORED, ZipFile

from takefork import media, providers
from takefork.core import RevisionConflict, build_review, reconcile_review

from .runtime import Conflict, Json, Workspace, new_id, selected_outputs, utc


def live_analysis(
    ws: Workspace,
    pid: str,
    approved_hash: str,
    *,
    api_key: str | None = None,
    progress: Callable[[Json], None] | None = None,
    cancelled: Callable[[], bool] = lambda: False,
    paused: Callable[[], bool] = lambda: False,
    resume: bool = False,
) -> Json:
    """No outbound operation is possible without the active immutable preview hash."""
    plan = ws.plan_object(pid, approved_hash)
    p = ws.get(pid)
    ws.source(p, strict=True)
    if plan.source_sha256 != p["probe"]["sha256"] or p["origin"] == "sample_hand_labeled":
        raise Conflict("This recording does not match the consent plan.")
    checkpoint = None
    if resume:
        checkpoint = p.get("checkpoint")
        if not checkpoint or p.get("approved_hash") != approved_hash:
            raise Conflict("Nothing to resume for this plan. Review the new scope first.")
    run_id = p["run_id"] if resume else new_id()
    public = plan.public()
    public.pop("frames", None)
    public.pop("refinement_frames", None)
    previous = p["review"]
    p.update(
        approved_hash=approved_hash,
        run_id=run_id,
        status="running",
        origin="live",
        task=plan.task,
        success=plan.success,
        plan=public,
        checkpoint=checkpoint,
        started_at=p.get("started_at", utc()) if resume else utc(),
    )
    # Do not show an old result under a newly approved description.
    if not resume:
        p["observations"], p["errors"], p["usage"] = [], [], {}
        p["unscanned"] = public["included"]
        p["previous_review"] = previous
        p["review"] = build_review(
            [], p["probe"]["duration_ms"], included=public["included"], run_id=run_id, origin="live"
        )
        p["review"]["revision"] = previous["revision"] + 1
    ws.store.save(p, expected_revision=previous["revision"])

    def event(e: Json) -> None:
        if cancelled():
            return
        if e.get("checkpoint") is not None:
            p["checkpoint"] = e["checkpoint"]
            with ws.lock:
                ws.store.save(p, expected_revision=p["review"]["revision"])
        if progress:
            progress(
                {
                    k: e[k]
                    for k in (
                        "stage",
                        "processed",
                        "remaining",
                        "calls",
                        "tokens",
                        "skipped",
                        "observations",
                    )
                    if k in e
                }
            )

    try:
        response = providers.run_plan(
            plan,
            approved_hash=approved_hash,
            api_key=api_key,
            cache=ws.store.cache(pid),
            on_event=event,
            cancelled=cancelled,
            paused=paused,
            resume=checkpoint,
        )
    except BaseException:
        with ws.lock:
            p["status"] = "partial"
            ws.store.save(p, expected_revision=p["review"]["revision"])
        raise
    if cancelled():
        response = {**response, "status": "cancelled"}
    revision = p["review"]["revision"]
    origin = "live"
    rows = response["observations"]
    # Preserve the distinction between local and provider results. Never inject
    # sample observations, even on an empty, rejected, or interrupted live job.
    new_review = build_review(
        rows,
        p["probe"]["duration_ms"],
        included=public["included"],
        run_id=run_id,
        origin=origin,
        unscanned=response["unscanned"],
    )
    # New edits made after a partial result are more recent than the
    # pre-scan snapshot. Do not erase them when a saved run is resumed.
    prior = previous if resume and previous.get("edits") else p.get("previous_review") or previous
    if prior.get("edits") or prior.get("conflicts"):
        new_review = reconcile_review(prior, new_review)
    new_review["revision"] = revision + 1
    p.update(
        status=response["status"],
        review=new_review,
        observations=rows,
        usage=response["usage"],
        unscanned=response["unscanned"],
        errors=response["errors"],
        checkpoint=response.get("checkpoint"),
        ended_at=utc(),
    )
    if p["status"] not in ("paused", "partial", "cancelled", "blocked"):
        p.pop("previous_review", None)
    run = {
        k: p[k]
        for k in (
            "run_id",
            "status",
            "started_at",
            "ended_at",
            "approved_hash",
            "usage",
            "unscanned",
            "errors",
            "plan",
        )
    }
    p.setdefault("runs", {})[run_id] = run
    with ws.lock:
        ws.store.save(p, expected_revision=revision)
    return response


class Job:
    """In-process session event log. SQLite owns durable observations and checkpoints."""

    def __init__(self, pid: str, kind: str):
        self.pid = pid
        self.id = new_id()
        self.kind = kind
        self.cancel = threading.Event()
        self.pause = threading.Event()
        self.done = threading.Event()
        self.wake = threading.Condition()
        self.events: list[Json] = []
        self.files: dict[str, Path] = {}
        self.emit(
            stage=kind,
            status="queued",
            processed=0,
            remaining=0,
            usage={},
            unscanned=[],
            done=False,
        )

    def emit(self, **fields: Any) -> None:
        with self.wake:
            if self.done.is_set():
                return
            prior = self.events[-1] if self.events else {}
            snapshot = {**prior, **fields, "seq": len(self.events) + 1, "job_id": self.id}
            if "observations" not in fields:
                snapshot.pop("observations", None)
            self.events.append(snapshot)
            if fields.get("done"):
                self.done.set()
            self.wake.notify_all()

    def current(self) -> Json:
        with self.wake:
            return dict(self.events[-1])

    def _ready(self, cursor: int) -> Callable[[], bool]:
        return lambda: len(self.events) > cursor or self.done.is_set()

    def stream(self, sequence: int) -> Iterator[str]:
        cursor = max(0, sequence)
        while True:
            with self.wake:
                self.wake.wait_for(self._ready(cursor), timeout=6)
                batch = self.events[cursor:]
                ended = self.done.is_set()
            if not batch and not ended:
                yield ": keepalive\n\n"
            for entry in batch:
                cursor = entry["seq"]
                yield f"id: {cursor}\ndata: {json.dumps(entry, separators=(',', ':'), allow_nan=False)}\n\n"
            if ended:
                break

    def control(self, action: str) -> Json:
        with self.wake:
            if self.done.is_set():
                raise Conflict("This job has finished. Start a new approved job to retry.")
            if action == "cancel":
                self.cancel.set()
                self.pause.clear()
                self.emit(status="cancelling")
            elif self.kind != "analysis" or self.cancel.is_set():
                raise Conflict("This operation cannot be paused or resumed.")
            elif action == "pause":
                self.pause.set()
                self.emit(status="pausing")
            elif action == "resume":
                self.pause.clear()
                self.emit(status="running")
            else:
                raise ValueError("Unknown control.")
            self.wake.notify_all()
            return self.current()


class Jobs:
    def __init__(self, ws: Workspace):
        self.ws = ws
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="takefork")
        self.all: dict[str, Job] = {}
        self.busy: set[str] = set()
        self.closed = False

    def close(self) -> None:
        self.closed = True
        for j in list(self.all.values()):
            if not j.done.is_set():
                with j.wake:
                    j.cancel.set()
                    j.pause.clear()
                    j.wake.notify_all()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def lookup(self, jid: str) -> Job:
        return self.all[jid]

    def check_idle(self, pid: str) -> None:
        if pid in self.busy or any(j.pid == pid and not j.done.is_set() for j in self.all.values()):
            raise Conflict("This project is busy. Pause or cancel its active job first.")

    def start(self, pid: str, kind: str, work: Callable[[Job], None]) -> Job:
        with self.ws.lock:
            self.check_idle(pid)
            if self.closed or sum(not j.done.is_set() for j in self.all.values()) >= 2:
                raise Conflict("Two jobs are already active. Finish one before continuing.")
            if kind == "analysis" and any(
                j.kind == "analysis" and not j.done.is_set() for j in self.all.values()
            ):
                raise Conflict("Finish your active analysis before starting another.")
            job = Job(pid, kind)
            self.all[job.id] = job

            def runner() -> None:
                try:
                    job.emit(status="running")
                    if not job.cancel.is_set():
                        work(job)
                    if not job.done.is_set():
                        job.emit(
                            status="cancelled" if job.cancel.is_set() else "complete", done=True
                        )
                except (
                    media.MediaError,
                    providers.ProviderError,
                    Conflict,
                    RevisionConflict,
                ) as exc:
                    job.emit(status="failed", error=str(exc), done=True)
                except Exception:  # noqa: BLE001 - do not expose provider internals
                    # Deliberately don't serialize credentials, HTTP exceptions, browser
                    # request bodies, local paths, frame data, or subprocess stderr.
                    job.emit(
                        status="failed",
                        error="Job stopped. Review the source, scope and local disk space.",
                        done=True,
                    )

            self.pool.submit(runner)
            return job

    def analyse(
        self, pid: str, approved_hash: str, api_key: str | None, resume: bool = False
    ) -> Job:
        plan = self.ws.plan_object(pid, approved_hash)
        self.ws.source(self.ws.get(pid), strict=True)

        def work(job: Job) -> None:
            resuming = resume
            job.emit(
                remaining=plan.planned_requests,
                stage="analysis",
                unscanned=plan.public()["unscanned"],
            )

            def event(data: Json) -> None:
                if job.cancel.is_set():
                    return
                tokens = data.get("tokens")
                calls = data.get("calls", 0)
                job.emit(**data, usage={"total_input_tokens": tokens, "requests": calls})

            while not job.cancel.is_set():
                result = live_analysis(
                    self.ws,
                    pid,
                    approved_hash,
                    api_key=api_key,
                    progress=event,
                    cancelled=job.cancel.is_set,
                    paused=job.pause.is_set,
                    resume=resuming,
                )
                if job.cancel.is_set():
                    break
                if result["status"] != "paused":
                    errors = result["errors"]
                    job.emit(
                        status=result["status"],
                        stage="review",
                        usage=result["usage"],
                        unscanned=result["unscanned"],
                        error=errors[0].get("message") if errors else None,
                        done=True,
                    )
                    break
                job.emit(status="paused")
                with job.wake:
                    job.wake.wait_for(lambda: not job.pause.is_set() or job.cancel.is_set())
                resuming = True
            if job.cancel.is_set():
                self.ws.discard_plan(pid)
                p = self.ws.get(pid)
                p["status"] = "cancelled"
                self.ws.store.save(p, expected_revision=p["review"]["revision"])

        return self.start(pid, "analysis", work)

    def export(self, pid: str, *, archive: bool = False, **options: Any) -> Job:
        p = self.ws.get(pid)
        if p["review"]["revision"] != options["revision"]:
            raise RevisionConflict("Refresh your review before exporting.")
        expected = selected_outputs(p["review"], options["demo"], options["evidence"])
        if (
            options["ranges"] != expected
            or not options["previewed"]
            or (options["evidence"] and not options["evidence_approved"])
        ):
            raise Conflict("Preview the selected ranges and explicitly confirm evidence.")

        def work(job: Job) -> None:
            dest = self.ws.temp / ("export-" + job.id)
            manifest = self.ws.export(pid, dest, **options)
            if job.cancel.is_set():
                shutil.rmtree(dest, ignore_errors=True)
                return
            files = [{"file": o["file"]} for o in manifest["outputs"]]
            if options["report"]:
                files.append({"file": "report.md"})
            files.append({"file": "manifest.json"})
            notice = None
            if archive:
                # Archive only the files written by this approved export. Do not
                # include the workspace, original recording, or unselected clips.
                title = "takefork-handoff.zip"
                staged = dest / ".handoff.tmp"
                try:
                    size = sum((dest / item["file"]).stat().st_size for item in files)
                    if shutil.disk_usage(dest).free < size + 1024 * 1024:
                        raise OSError("insufficient disk space")
                    with ZipFile(staged, "x", compression=ZIP_STORED) as package:
                        for item in files:
                            if job.cancel.is_set():
                                break
                            package.write(dest / item["file"], arcname=item["file"])
                    if not job.cancel.is_set():
                        staged.rename(dest / title)
                        files.insert(0, {"file": title})
                except OSError:
                    notice = "The ZIP could not be written. Your individual files are ready."
                finally:
                    staged.unlink(missing_ok=True)
            if job.cancel.is_set():
                shutil.rmtree(dest, ignore_errors=True)
                return
            for item in files:
                aid = new_id()
                job.files[aid] = dest / item["file"]
                item["url"] = f"/v1/jobs/{job.id}/download/{aid}"
            job.emit(
                status="complete",
                stage="export",
                processed=len(files),
                remaining=0,
                files=files,
                notice=notice,
                done=True,
            )

        return self.start(pid, "export", work)

    def delete(self, pid: str) -> None:
        with self.ws.lock:
            if pid in self.busy:
                raise Conflict("A local scan is active. Wait for it to finish before deleting.")
            self.busy.add(pid)
            related = [j for j in self.all.values() if j.pid == pid]
        try:
            for j in related:
                with j.wake:
                    j.cancel.set()
                    j.pause.clear()
                    j.wake.notify_all()
            for j in related:
                if not j.done.wait(timeout=60):
                    raise Conflict("Cancellation is still in progress. Try deletion again shortly.")
                self.all.pop(j.id, None)
                shutil.rmtree(self.ws.temp / ("export-" + j.id), ignore_errors=True)
            self.ws.delete(pid)
        finally:
            with self.ws.lock:
                self.busy.discard(pid)
