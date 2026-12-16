"""T07, T09: persistence, invalidation, optimistic writes and local deletion."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from takefork.core import RevisionConflict, build_review
from takefork.store import Store, cache_key


def sample(pid="p"):
    return {
        "id": pid,
        "origin": "manual",
        "title": "Test " + pid,
        "run_id": "r1",
        "review": build_review([], 36000, origin="manual"),
        "observations": [],
        "source": "demo with spaces/recording.webm",
        "extra": {"custom": True},
    }


def test_reopen_review_undo_and_preserve_original(tmp_path):
    path = tmp_path / "workspace.sqlite"
    source = tmp_path / "source.mp4"
    source.write_bytes(b"original")
    original = sample()
    original["source"] = str(source)
    with Store(path) as store:
        store.save(original)
        changed = store.edit(
            "p", {"op": "add", "start_ms": 100, "end_ms": 5000, "anchor_ms": 2000}, 0
        )
        ident = changed["review"]["attempts"][0]["id"]
        store.edit("p", {"op": "use_for_demo", "id": ident}, 1)
        with pytest.raises(RevisionConflict):
            store.save(original, expected_revision=0)
        assert store.run("p", "r1")["origin"] == "manual"
    with Store(path) as store:
        assert store.list()[0]["extra"] == {"custom": True}
        assert store.get("p")["review"]["outputs"][0]["range_ms"] == [100, 5000]
        assert store.edit("p", {"op": "undo"}, 2)["review"]["outputs"] == []
        assert [r["revision"] for r in store.history("p")] == [1, 2, 3]
        assert store.delete("p") and not store.delete("p")
        assert store.history("p") == []
        with pytest.raises(KeyError):
            store.get("p")
        with pytest.raises(KeyError):
            store.run("p", "r1")
    assert source.read_bytes() == b"original"


def test_concurrent_writers_cannot_both_commit(tmp_path):
    store = Store(tmp_path / "test.sqlite")
    store.save(sample())

    def compete(_):
        try:
            store.edit("p", {"op": "add", "start_ms": 0, "end_ms": 2000}, 0)
        except RevisionConflict:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(compete, [1, 2])) == [False, True]
    assert len(store.history("p")) == 1
    assert store.get("p")["review"]["revision"] == 1


def test_content_cache_keys_bind_every_parameter_and_preserve_order():
    base = {
        "model": "test",
        "task": "demo",
        "cue": "joined",
        "frames": ["f1", "f2"],
        "resolution": "high",
        "version": 1,
        "questions": {"a": "A?", "b": "B?"},
    }
    key = cache_key(**base)
    assert cache_key(**{**base, "questions": {"b": "B?", "a": "A?"}}) == key
    for field in base:
        assert cache_key(**{**base, field: "changed"}) != key
    assert cache_key(**{**base, "frames": ["f2", "f1"]}) != key


def test_cache_cleanup_and_shared_results(tmp_path):
    db = tmp_path / "state.db"
    with Store(db) as store:
        for pid in ("p", "q"):
            store.save(sample(pid))
        cache = store.cache("p")
        cache["hash"] = {"score": 0.0}
        assert len(cache) == 1 and "hash" in cache
    with Store(db) as store:
        assert store.cache("q")["hash"] == {"score": 0.0}
        store.delete("p")
        assert store.cache_get("hash") == {"score": 0.0}
        store.delete("q")
        assert store.cache_get("hash") is None
        with pytest.raises(KeyError):
            store.cache_put("later", {"score": 0.9}, project_id="q")
        assert store.cache_get("later") is None


def test_memory_store_and_schema_guard(tmp_path):
    with Store(":memory:") as memory:
        memory.save(sample())
        assert memory.get("p") == sample()
        memory.cache_put("plain", {"v": 1})
        assert memory.cache_get("plain") == {"v": 1}
        del memory.cache()["plain"]
        assert not memory.cache()
    path = tmp_path / "future.db"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version=998")
    with pytest.raises(ValueError, match="newer"):
        Store(path)


def test_invalid_edit_rolls_back(tmp_path):
    store = Store(tmp_path / "state.db")
    store.save(sample())
    with pytest.raises(ValueError):
        store.edit("p", {"op": "add", "start_ms": 0, "end_ms": 50000}, 0)
    assert store.get("p") == sample()
    assert not store.history("p")
