"""Local project lifetime and shared CLI/browser operations.

Only trusted CLI code registers an external path. Web uploads and exports live in
managed, opaque directories; originals are never an unlink target.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from takefork import media, providers
from takefork.core import RevisionConflict, build_review, reconcile_review
from takefork.core.models import normalized_spans
from takefork.store import Store

Json = dict[str, Any]
PACKAGE = Path(__file__).resolve().parents[1]
UI = PACKAGE / "_ui"
SAMPLE = PACKAGE / "_sample"
if not SAMPLE.is_dir():
    SAMPLE = PACKAGE.parents[1] / "examples" / "sample"

KEY = re.compile(r"[0-9a-f]{32}\Z")
TITLE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}\Z")
MAX_UPLOAD = 2 * 1024**3
RESERVE = 64 * 1024**2


class Conflict(ValueError):
    """An action requires a fresh review or a new plan."""


def utc() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def new_id() -> str:
    return uuid.uuid4().hex


def digest(path: Path) -> str:
    try:
        if not path.is_file() or path.stat().st_size > MAX_UPLOAD:
            raise OSError
        with path.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except OSError as exc:
        raise Conflict("Recording unavailable. Relink the original recording locally.") from exc


def spans(included: list | None, duration_ms: int) -> list[list[int]]:
    if included is not None and (not included or len(included) > 128):
        raise ValueError("Select between one and 128 time ranges.")
    return normalized_spans(duration_ms, included)


def selected_outputs(review: Json, demo: bool, evidence: bool) -> list[Json]:
    if not demo and not evidence:
        raise ValueError("Choose at least one clip.")
    outputs = review["outputs"]
    clips = [
        o
        for o in outputs
        if (o["file"] == "demo.mp4" and demo) or (o["file"].startswith("evidence/") and evidence)
    ]
    if demo and not any(o["file"] == "demo.mp4" for o in clips):
        raise Conflict("No clean take selected. Review the ending or mark one manually.")
    if evidence and not any(o["file"].startswith("evidence/") for o in clips):
        raise Conflict("No evidence selected. Review the attempts first.")
    return [{"file": o["file"], "range_ms": list(o["range_ms"])} for o in clips]


def _cleanup_abandoned(directory: Path) -> None:
    """Reclaim private sampling workspaces left behind by a killed process."""
    if os.name != "posix":  # os.kill(pid, 0) is not a harmless existence check on Windows.
        return
    for folder in directory.glob("session-*-*"):
        if not folder.is_dir() or folder.is_symlink():
            continue
        try:
            pid = int(folder.name.split("-")[1])
            if pid < 1:
                continue
            os.kill(pid, 0)
        except ProcessLookupError:
            shutil.rmtree(folder, ignore_errors=True)
        except (OSError, ValueError):
            continue


class Workspace:
    """One private, per-local-user SQLite workspace and session-scoped plan cache."""

    def __init__(self, home: Path | str | None = None):
        self.home = (
            Path(home or os.environ.get("TAKEFORK_HOME") or Path.home() / ".takefork")
            .expanduser()
            .resolve()
        )
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.managed = self.home / "projects"
        self.managed.mkdir(mode=0o700, exist_ok=True)
        self.store = Store(self.home / "takefork.sqlite3")
        _cleanup_abandoned(self.home)
        self._temp = tempfile.TemporaryDirectory(prefix=f"session-{os.getpid()}-", dir=self.home)
        self.temp = Path(self._temp.name)
        self._plans: dict[str, tuple[Any, Path]] = {}
        self.lock = threading.RLock()
        self.decoder = threading.BoundedSemaphore(2)
        self.asset_lock = threading.Lock()
        self._checked: dict[str, tuple[int, int, int]] = {}

    def close(self) -> None:
        self._plans.clear()
        self._temp.cleanup()
        self.store.close()

    def projects(self) -> list[Json]:
        return [{k: p[k] for k in ("id", "title", "origin")} for p in self.store.list()]

    def resolve(self, identifier: str) -> Json:
        if KEY.fullmatch(identifier):
            with contextlib.suppress(KeyError):
                return self.store.get(identifier)
        for p in self.projects():
            if p["title"] == identifier:
                return self.store.get(p["id"])
        raise KeyError("Project not found.")

    def get(self, project_id: str) -> Json:
        if not KEY.fullmatch(project_id):
            raise KeyError("Project not found.")
        return self.store.get(project_id)

    def folder(self, project_id: str) -> Path:
        if not KEY.fullmatch(project_id):
            raise KeyError("Project not found.")
        path = self.managed / project_id
        if path.is_symlink():
            raise ValueError("Workspace is not valid. Choose a private local folder.")
        return path

    def source(self, project: Json, *, strict: bool = False) -> Path:
        path = (
            SAMPLE / "source.mp4"
            if project["origin"] == "sample_hand_labeled"
            else Path(project["source"])
        )
        try:
            stat = path.stat()
        except OSError as exc:
            raise Conflict(
                "Source unavailable. Use takefork relink with the original file."
            ) from exc
        stamp = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
        if strict or self._checked.get(project["id"]) != stamp:
            if digest(path) != project["probe"]["sha256"]:
                raise Conflict("Source changed. Relink the matching original before review.")
            self._checked[project["id"]] = stamp
        return path

    def relink(self, title: str, replacement: Path) -> Json:
        p = self.resolve(title)
        if p["origin"] == "sample_hand_labeled":
            raise ValueError("Reinstall the package to restore the bundled sample.")
        if digest(replacement) != p["probe"]["sha256"]:
            raise Conflict("This is a different recording. The original hash must match.")
        p["source"] = str(replacement.resolve())
        self._checked.pop(p["id"], None)
        return self.store.save(p, expected_revision=p["review"]["revision"])

    def _insert(self, project: Json, *, unique_title: bool = False) -> Json:
        with self.lock:
            titles = {row["title"] for row in self.projects()}
            if project["title"] in titles:
                if not unique_title:
                    raise Conflict("Project name already used. Choose another name.")
                base = project["title"]
                suffix = 2
                while True:
                    tag = f"-{suffix}"
                    proposed = base[: 96 - len(tag)] + tag
                    if proposed not in titles:
                        project["title"] = proposed
                        break
                    suffix += 1
            return self.store.save(project)

    def sample(self, title: str = "sample") -> Json:
        if not TITLE.fullmatch(title):
            raise ValueError("Use 1–96 letters, numbers, underscores, hyphens or dots.")
        try:
            old = self.resolve(title)
        except KeyError:
            pass
        else:
            if old["origin"] != "sample_hand_labeled":
                raise Conflict("A recording already uses this name. Choose another name.")
            self.source(old, strict=True)
            return old
        manifest = json.loads((SAMPLE / "manifest.json").read_text(encoding="utf-8"))
        rows = json.loads((SAMPLE / "observations.json").read_text(encoding="utf-8"))
        with self.decoder:
            info = media.probe(SAMPLE / "source.mp4")
        if info["duration_ms"] != manifest["duration_ms"] or (
            manifest.get("source_sha256") and info["sha256"] != manifest["source_sha256"]
        ):
            raise Conflict("The staged sample does not match its manifest. Reinstall TakeFork.")
        review = build_review(
            rows, info["duration_ms"], origin="sample_hand_labeled", run_id="sample"
        )
        # Replay uses the actual hand-labelled observation stream through the
        # same policy as live analysis. The separately captured manifest is an
        # assertion, never a fallback for a broken detector.
        actual = [
            {
                key: a[key]
                for key in ("id", "start_ms", "end_ms", "anchor_ms", "outcome_ms", "outcome")
            }
            for a in review["attempts"]
        ]
        if (
            actual != manifest["attempts"]
            or review["outputs"] != manifest["outputs"]
            or not review["pair"]
            or any(review["pair"].get(k) != v for k, v in manifest["pair"].items())
        ):
            raise Conflict(
                "Sample observations and capture labels do not agree. Reinstall the matching version."
            )
        for attempt in review["attempts"]:
            attempt["score"] = None  # No model confidence claims in fixture mode.
        review["pair"]["confirmed"] = True
        review["pair"]["divergence_ms"] = [review["pair"]["offset_ms"]] * 2
        return self._insert(
            {
                "id": new_id(),
                "title": title,
                "probe": info,
                "source": "bundled",
                "task": manifest.get("task", "Join the waitlist"),
                "success": manifest.get("success", "A confirmation says I joined."),
                "origin": "sample_hand_labeled",
                "status": "ready",
                "review": review,
                "observations": rows,
                "unscanned": [],
                "created_at": utc(),
                "run_id": "sample",
            }
        )

    def register(self, path: Path, title: str | None = None, *, managed: bool = False) -> Json:
        if title is not None and not TITLE.fullmatch(title):
            raise ValueError("Use 1–96 letters, numbers, underscores, hyphens or dots.")
        with self.decoder:
            info = media.probe(path)
        pid = new_id()
        if managed:
            folder = self.folder(pid)
            folder.mkdir(mode=0o700)
            target = folder / ("source." + info["container"])
            path.replace(target)
            path = target
        try:
            review = build_review([], info["duration_ms"], origin="manual")
            return self._insert(
                {
                    "run_id": "",
                    "id": pid,
                    "title": title or f"Recording {pid[:8]}",
                    "origin": "manual",
                    "status": "unscanned",
                    "source": str(path.resolve()),
                    "probe": info,
                    "created_at": utc(),
                    "task": "",
                    "success": "",
                    "observations": [],
                    "review": review,
                    "unscanned": [[0, info["duration_ms"]]],
                },
                unique_title=managed,
            )
        except BaseException:
            if managed:
                shutil.rmtree(self.folder(pid), ignore_errors=True)
            raise

    def review(self, pid: str) -> Json:
        p = self.get(pid)
        self.source(p)
        base = f"/v1/projects/{pid}"
        return {
            **p["review"],
            "project_id": pid,
            "id": pid,
            "title": p["title"],
            "media_url": base + "/media",
            "thumbnail_url": base + "/thumbnail",
            "probe": {**p["probe"], "available_bytes": shutil.disk_usage(self.home).free},
            **{
                k: p[k]
                for k in ("task", "success", "status", "origin", "observations", "unscanned")
            },
            "usage": p.get("usage", {}),
            "errors": p.get("errors", []),
            "run_id": p.get("run_id", ""),
        }

    def player_path(self, pid: str) -> Path:
        p = self.get(pid)
        path = self.source(p)
        if p["origin"] == "sample_hand_labeled" and not p["probe"]["has_audio"]:
            return path
        with self.asset_lock:
            folder = self.folder(pid)
            folder.mkdir(mode=0o700, exist_ok=True)
            proxy = folder / "silent.mp4"
            if not proxy.is_file():
                with self.decoder:
                    media.make_proxy(path, proxy)
            return proxy

    def discard_plan(self, pid: str) -> None:
        last = self._plans.pop(pid, None)
        if last:
            shutil.rmtree(last[1], ignore_errors=True)

    def delete(self, pid: str) -> None:
        self.get(pid)
        self.discard_plan(pid)
        self.store.delete(pid)
        self._checked.pop(pid, None)
        shutil.rmtree(self.folder(pid), ignore_errors=True)

    def plan(
        self,
        pid: str,
        *,
        task: str,
        success: str,
        included: list | None = None,
        max_requests: int = 60,
        detectors: Any = None,
    ) -> Json:
        p = self.get(pid)
        if p["origin"] == "sample_hand_labeled":
            raise ValueError(
                "Sample replay never sends frames. Open a separate recording for live analysis."
            )
        if not task.strip() or not success.strip() or max(len(task), len(success)) > 1000:
            raise ValueError("Provide a task and a visible success cue (1–1000 characters each).")
        if type(max_requests) is not int or not 1 <= max_requests <= 60:
            raise ValueError("Choose a request ceiling between 1 and 60.")
        src = self.source(p, strict=True)
        included = spans(included, p["probe"]["duration_ms"])
        if shutil.disk_usage(self.home).free < RESERVE:
            raise ValueError("Not enough local disk space to prepare frames.")
        self.discard_plan(pid)
        folder = Path(tempfile.mkdtemp(dir=self.temp))
        try:
            with self.decoder:
                base, refine = media.sample_plan(src, included, temp_dir=folder)
            result = providers.make_plan(
                base,
                task=task,
                success=success,
                source_sha256=p["probe"]["sha256"],
                included=included,
                max_requests=max_requests,
                detectors=detectors,
                refine_frames=refine,
                sampler_version=media.SAMPLER_VERSION,
            )
            public = result.public()
            frames = []
            for i, frame in enumerate((*result.frames, *result.refine_frames)):
                url = f"/v1/projects/{pid}/frames/{result.plan_hash}/{i}"
                frames.append(
                    {
                        "timestamp_ms": frame.timestamp_ms,
                        "url": url,
                        "refinement": i >= len(result.frames),
                        "reasons": list(frame.reasons),
                    }
                )
            public.update(
                frames=frames,
                checks=list(public["detectors"]),
                refinements=len(result.refine_frames),
            )
            self._plans[pid] = result, folder
            return public
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def plan_object(self, pid: str, plan_hash: str) -> Any:
        if pid not in self._plans or not secrets.compare_digest(
            self._plans[pid][0].plan_hash, plan_hash
        ):
            raise Conflict("This plan has changed or expired. Preview a fresh plan.")
        return self._plans[pid][0]

    def frame(self, pid: str, plan_hash: str, index: int) -> bytes:
        plan = self.plan_object(pid, plan_hash)
        items = (*plan.frames, *plan.refine_frames)
        if not 0 <= index < len(items):
            raise KeyError("No such frame.")
        return items[index].read()

    def edit(self, pid: str, revision: int, edit: Json) -> Json:
        p = self.get(pid)
        self.source(p)
        if edit.get("op") == "scope":
            if p["origin"] != "manual":
                raise Conflict("Adjust a live scope with a new consent plan.")
            included = spans(edit.get("included"), p["probe"]["duration_ms"])
            updated = build_review(
                [], p["probe"]["duration_ms"], included=included, origin="manual"
            )
            p["review"] = reconcile_review(p["review"], updated)
            p["review"]["revision"] = revision + 1
            for k in ("task", "success"):
                if k in edit:
                    if not isinstance(edit[k], str) or len(edit[k]) > 1000:
                        raise ValueError("Task and cue must be at most 1000 characters.")
                    p[k] = edit[k]
            p["unscanned"] = included
            self.discard_plan(pid)
            self.store.save(p, expected_revision=revision)
        else:
            self.store.edit(pid, edit, expected_revision=revision)
        return self.review(pid)

    def export(
        self,
        pid: str,
        out_dir: Path,
        revision: int,
        *,
        demo: bool,
        evidence: bool,
        report: bool,
        previewed: bool,
        evidence_approved: bool,
        ranges: list[Json],
        share_text: bool = False,
    ) -> Json:
        p = self.get(pid)
        src = self.source(p, strict=True)
        review = p["review"]
        if revision != review["revision"]:
            raise RevisionConflict("Review changed. Recheck your export.")
        expected = selected_outputs(review, demo, evidence)
        if ranges != expected or not previewed or (evidence and not evidence_approved):
            raise Conflict("Preview the exact selected ranges and explicitly approve any evidence.")
        with self.decoder:
            manifest = media.export_bundle(
                src,
                out_dir,
                {
                    **review,
                    "task": p["task"],
                    "share_text": share_text,
                    "success": p["success"],
                    "source_sha256": p["probe"]["sha256"],
                },
                demo=demo,
                evidence=evidence,
                report=report,
                evidence_approved=evidence_approved,
            )
        with self.lock:
            current = self.get(pid)
            current.setdefault("exports", []).append(
                {"revision": revision, "created_at": utc(), "manifest": manifest}
            )
            self.store.save(current, expected_revision=current["review"]["revision"])
        return manifest
