"""Local SQLite workspace. A single transaction covers an edit and its history."""

from __future__ import annotations

import builtins
import hashlib
import json
import sqlite3
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Self
from uuid import uuid4

from takefork.core import RevisionConflict, apply_edit

Record = dict[str, Any]
VERSION = 1

# Each migration is a sequence of statements, not executescript() (which commits
# before executing). All schema changes and user_version updates roll back on error.
_MIGRATIONS = {
    1: (
        (
            "CREATE TABLE projects (id TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
            "snapshot TEXT NOT NULL, title TEXT UNIQUE)"
        ),
        (
            "CREATE TABLE edits (project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE, "
            "edit_id TEXT NOT NULL, revision INTEGER NOT NULL, event TEXT NOT NULL, "
            "PRIMARY KEY(project_id,edit_id))"
        ),
        (
            "CREATE TABLE runs (project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE, "
            "run_id TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(project_id,run_id))"
        ),
        (
            "CREATE TABLE exports (project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE, "
            "identity TEXT NOT NULL, manifest TEXT NOT NULL, PRIMARY KEY(project_id,identity))"
        ),
        "CREATE TABLE cache (key TEXT PRIMARY KEY, value TEXT NOT NULL, shared INTEGER NOT NULL)",
        (
            "CREATE TABLE owners (key TEXT NOT NULL REFERENCES cache(key) ON DELETE CASCADE, "
            "project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE, "
            "PRIMARY KEY(key,project_id))"
        ),
        "CREATE INDEX owner_by_project ON owners(project_id)",
    ),
}


def _json(value: Any) -> str:
    return json.dumps(
        value, separators=(",", ":"), ensure_ascii=False, sort_keys=True, allow_nan=False
    )


def cache_key(**metadata: Any) -> str:
    """Callers supply ordered media hashes, labels, model/task/cue and policy versions."""
    return hashlib.sha256(_json(metadata).encode("utf-8")).hexdigest()


def _revision(project: Record) -> int:
    value = project.get("review", {}).get("revision", 0)
    if type(value) is not int or value < 0:
        raise ValueError("Invalid revision")
    return value


class Store:
    """One connection per operation. Writers lock before comparing revisions."""

    def __init__(self, db_path: Path | str):
        self.memory = str(db_path) == ":memory:"
        self._keep: sqlite3.Connection | None = None
        if self.memory:
            self.path = f"file:tf-{uuid4().hex}?mode=memory&cache=shared"
            self._keep = self._connect()
        else:
            path = Path(db_path)
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.path = str(path)
        with self._transaction(write=True, initialize=True) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > VERSION:
                raise ValueError("Workspace requires a newer version of TakeFork")
            for step in range(version + 1, VERSION + 1):
                for statement in _MIGRATIONS[step]:
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {step}")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, isolation_level=None, timeout=10, uri=self.memory)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        return db

    @contextmanager
    def _transaction(
        self, *, write: bool = False, initialize: bool = False
    ) -> Iterator[sqlite3.Connection]:
        db = self._connect()
        try:
            if initialize and not self.memory:
                db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def close(self) -> None:
        if self._keep is not None:
            self._keep.close()
            self._keep = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @staticmethod
    def _read(db: sqlite3.Connection, project_id: str) -> Record:
        row = db.execute("SELECT snapshot FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise KeyError("Project not found")
        return json.loads(row[0])

    def get(self, project_id: str) -> Record:
        with self._transaction() as db:
            return self._read(db, project_id)

    def list(self) -> list[Record]:
        with self._transaction() as db:
            return [
                json.loads(row[0])
                for row in db.execute("SELECT snapshot FROM projects ORDER BY rowid")
            ]

    @staticmethod
    def _write(db: sqlite3.Connection, project: Record, expected_revision: int | None) -> None:
        pid = project.get("id")
        if not isinstance(pid, str) or not pid:
            raise ValueError("Project ID is required")
        row = db.execute("SELECT revision FROM projects WHERE id=?", (pid,)).fetchone()
        if expected_revision is not None:
            if not row:
                raise KeyError("Project not found")
            if type(expected_revision) is not int or row[0] != expected_revision:
                raise RevisionConflict("The review changed. Reload it before saving.")
        revision = _revision(project)
        if row and revision < row[0]:
            raise RevisionConflict("The stored review is newer.")
        try:
            db.execute(
                "INSERT INTO projects(id,revision,snapshot,title) VALUES(?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET revision=excluded.revision, "
                "snapshot=excluded.snapshot, title=excluded.title",
                (pid, revision, _json(project), project.get("title")),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("Project name is already in use") from exc
        review = project.get("review", {})
        for event in review.get("edits", []):
            db.execute(
                "INSERT OR IGNORE INTO edits(project_id,edit_id,revision,event) VALUES(?,?,?,?)",
                (pid, event["edit_id"], event["revision"], _json(event)),
            )
        if run := project.get("run_id"):
            # Archive the observed evidence before a rescan replaces the active run.
            state = {
                k: project[k]
                for k in (
                    "model",
                    "origin",
                    "plan_hash",
                    "settings",
                    "task",
                    "success",
                    "started_at",
                    "finished_at",
                    "ended_at",
                    "approved_hash",
                    "plan",
                    "observations",
                    "status",
                    "usage",
                    "unscanned",
                    "errors",
                    "detectors",
                    "run",
                )
                if k in project
            }
            state.update({k: review[k] for k in ("included", "policy_version") if k in review})
            db.execute(
                "INSERT INTO runs(project_id,run_id,state) VALUES(?,?,?) "
                "ON CONFLICT(project_id,run_id) DO UPDATE SET state=excluded.state",
                (pid, run, _json(state)),
            )
        for export in project.get("exports", []):
            db.execute(
                "INSERT OR IGNORE INTO exports(project_id,identity,manifest) VALUES(?,?,?)",
                (pid, cache_key(export=export), _json(export)),
            )

    def save(self, project: Record, expected_revision: int | None = None) -> Record:
        with self._transaction(write=True) as db:
            self._write(db, project, expected_revision)
            return self._read(db, project["id"])

    def edit(self, project_id: str, edit: Record, expected_revision: int) -> Record:
        if type(expected_revision) is not int:
            raise ValueError("Expected a review revision")
        with self._transaction(write=True) as db:
            project = self._read(db, project_id)
            project["review"] = apply_edit(project["review"], edit, expected_revision)
            self._write(db, project, expected_revision)
            return project

    def history(self, project_id: str) -> builtins.list[Record]:
        with self._transaction() as db:
            return [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT event FROM edits WHERE project_id=? ORDER BY revision,rowid",
                    (project_id,),
                )
            ]

    def run(self, project_id: str, run_id: str) -> Record:
        with self._transaction() as db:
            row = db.execute(
                "SELECT state FROM runs WHERE project_id=? AND run_id=?", (project_id, run_id)
            ).fetchone()
            if not row:
                raise KeyError("Run not found")
            return json.loads(row[0])

    def delete(self, project_id: str) -> bool:
        with self._transaction(write=True) as db:
            removed = db.execute("DELETE FROM projects WHERE id=?", (project_id,)).rowcount
            db.execute(
                "DELETE FROM cache WHERE shared=0 AND NOT EXISTS "
                "(SELECT 1 FROM owners WHERE owners.key=cache.key)"
            )
            return bool(removed)

    def cache_get(self, key: str, project_id: str | None = None) -> Record | None:
        with self._transaction(write=project_id is not None) as db:
            row = db.execute("SELECT value FROM cache WHERE key=?", (key,)).fetchone()
            if row is None:
                return None
            if project_id is not None:
                self._own(db, key, project_id)
            return json.loads(row[0])

    @staticmethod
    def _own(db: sqlite3.Connection, key: str, project_id: str) -> None:
        try:
            db.execute(
                "INSERT OR IGNORE INTO owners(key,project_id) VALUES(?,?)", (key, project_id)
            )
        except sqlite3.IntegrityError as exc:
            raise KeyError("Project not found") from exc

    def cache_put(self, key: str, value: Record, project_id: str | None = None) -> None:
        with self._transaction(write=True) as db:
            db.execute(
                "INSERT INTO cache(key,value,shared) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, _json(value), int(project_id is None)),
            )
            if project_id is not None:
                self._own(db, key, project_id)

    def cache(self, project_id: str | None = None) -> Cache:
        return Cache(self, project_id)


class Cache(MutableMapping[str, Record]):
    """Exact-key sharing between runs, deleted with the last referencing project."""

    def __init__(self, store: Store, project_id: str | None):
        self.store = store
        self.project_id = project_id

    def __getitem__(self, key: str) -> Record:
        value = self.store.cache_get(key, self.project_id)
        if value is None:
            raise KeyError("No cached decision")
        return value

    def __setitem__(self, key: str, value: Record) -> None:
        self.store.cache_put(key, value, self.project_id)

    def __iter__(self) -> Iterator[str]:
        with self.store._transaction() as db:
            return iter([row[0] for row in db.execute("SELECT key FROM cache ORDER BY key")])

    def __len__(self) -> int:
        with self.store._transaction() as db:
            return int(db.execute("SELECT COUNT(*) FROM cache").fetchone()[0])

    def __delitem__(self, key: str) -> None:
        with self.store._transaction(write=True) as db:
            if not db.execute("DELETE FROM cache WHERE key=?", (key,)).rowcount:
                raise KeyError("No cached decision")


__all__ = ["Cache", "RevisionConflict", "Store", "cache_key"]
