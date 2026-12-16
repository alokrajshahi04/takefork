"""Bounded, resumable execution of a locally approved Decisions plan.

The scheduling thread owns the cache and counters. Worker threads only send
one immutable payload; even redirects and error responses are never retried
outside the scheduler.
"""

from __future__ import annotations

import hmac
import os
import random
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Any

import httpx

from .decisions import (
    MESSAGES,
    RETRYABLE,
    STOP_QUEUE,
    Question,
    Reply,
    probability,
    questions_for,
    request_bytes,
    send,
    window_identity,
)
from .detectors import ProviderError
from .plan import (
    ADAPTER_VERSION,
    MODEL,
    PRICE,
    QUESTION_VERSION,
    Plan,
    Range,
    Window,
    digest,
    merge_ranges,
    windows_for,
)

Json = dict[str, Any]
Signal = Callable[[], bool]
MAX_BACKOFF = 30


@dataclass
class _Batch:
    window: Window
    identity: str
    questions: dict[str, Question]
    known: Json
    remaining: dict[str, Question]
    attempts: int = 0


def _false() -> bool:
    return False


def _count(data: Json, key: str) -> int:
    value = data.get(key, 0)
    if type(value) is not int or value < 0:
        raise ProviderError("bad_resume", "Invalid checkpoint. Request a new plan.")
    return value


def _refine_windows(plan: Plan, rows: list[Json]) -> tuple[Window, ...]:
    """Use only already-approved, distinct, denser frames near candidate onsets."""
    if not plan.refine_frames:
        return ()
    spans: list[Range] = []
    for lo, hi in plan.included:
        last: dict[str, bool] = {}
        for row in sorted(rows, key=lambda item: item["timestamp_ms"]):
            pts = row["timestamp_ms"]
            if not lo <= pts < hi:
                continue
            for field in ("error", "success"):
                value = row["scores"].get(field)
                active = value is not None and value >= 0.60
                if active and not last.get(field):
                    spans.append((max(lo, pts - 1000), min(hi, pts + 1001)))
                last[field] = active
    merged = tuple((a, b) for a, b in merge_ranges(spans))
    return windows_for(plan.refine_frames, merged)


class _Runner:
    def __init__(
        self,
        plan: Plan,
        resume: Json | None,
        cache: Any,
        project_id: str | None,
        on_event: Callable[[Json], None] | None,
        cancelled: Signal,
        paused: Signal,
    ) -> None:
        self.plan = plan
        if resume is not None and (
            not isinstance(resume, dict)
            or resume.get("plan_hash") != plan.plan_hash
            or "calls" not in resume
        ):
            raise ProviderError(
                "bad_resume", "Consent changed. A new plan and approval are required."
            )
        previous = resume or {}
        self.calls = _count(previous, "calls")
        self.received = _count(previous, "received")
        self.observed_tokens = _count(previous, "observed_tokens")
        self.token_responses = _count(previous, "token_responses")
        self.bytes_sent = _count(previous, "bytes_sent")
        self.images_sent = _count(previous, "images_sent")
        if (
            self.calls > plan.max_requests
            or self.received > self.calls
            or self.token_responses > self.calls
        ):
            raise ProviderError("bad_resume", "Invalid checkpoint counters.")
        self.inline = cache is None
        self.cache = cache if cache is not None else dict(previous.get("results", {}))
        self.project_id = project_id
        self.on_event = on_event
        self.cancelled = cancelled
        self.paused = paused
        self.processed = 0
        self.cache_hits = 0
        self.stage = "base"
        self.status = "running"
        self.errors: list[Json] = []
        self.rows: list[Json] = []
        self.unscanned: list[Range] = list(plan.unscanned)
        self.completed: set[Range] = set()
        self.scheduled = plan.planned_requests
        self.task_id = digest([plan.task, plan.success])[:20]
        self.started = time.monotonic()
        self.first_result_ms: int | None = None
        self.blocked_until = 0.0
        # A resumed run may use a different key. A transport response alone
        # (especially a 429) does not establish permission to fill the queue.
        self.ready = False

    def checkpoint(self) -> Json:
        state = {
            "plan_hash": self.plan.plan_hash,
            "calls": self.calls,
            "received": self.received,
            "observed_tokens": self.observed_tokens,
            "token_responses": self.token_responses,
            "bytes_sent": self.bytes_sent,
            "images_sent": self.images_sent,
        }
        if self.inline:
            state["results"] = dict(self.cache)
        return state

    @property
    def tokens(self) -> int | None:
        return self.observed_tokens if self.calls and self.token_responses == self.calls else None

    def emit(self, rows: list[Json] | None = None) -> None:
        if self.on_event:
            self.on_event(
                {
                    "stage": self.stage,
                    "processed": self.processed,
                    "remaining": self.scheduled - self.processed,
                    "calls": self.calls,
                    "tokens": self.tokens,
                    "skipped": merge_ranges(self.unscanned),
                    "checkpoint": self.checkpoint(),
                    "observations": rows or [],
                    "status": self.status,
                    "usage": {
                        "total_input_tokens": self.tokens,
                        "requests": self.calls,
                        "bytes_sent": self.bytes_sent,
                        "images_sent": self.images_sent,
                        "observed_input_tokens": self.observed_tokens,
                    },
                }
            )

    def load(self, window: Window) -> _Batch:
        identity = window_identity(self.plan, window)
        cached = (
            self.cache.cache_get(identity)
            if hasattr(self.cache, "cache_get")
            else self.cache.get(identity)
        ) or {}
        questions = questions_for(self.plan, window)
        known = {}
        if isinstance(cached, dict):
            for name, q in questions.items():
                value = cached.get(q.fingerprint)
                if (
                    isinstance(value, dict)
                    and value.get("hash") == q.fingerprint
                    and probability(value.get("probability")) is not None
                ):
                    known[name] = value
        self.cache_hits += len(known)
        return _Batch(
            window,
            identity,
            questions,
            known,
            {k: q for k, q in questions.items() if k not in known},
        )

    def persist(self, batch: _Batch, answer: Reply) -> None:
        if not answer.answers:
            return
        # Only probabilities and request/question IDs enter the cache, never
        # image data, credentials, paths or the provider's response text.
        if hasattr(self.cache, "cache_get"):
            prior = self.cache.cache_get(batch.identity)
        else:
            prior = self.cache.get(batch.identity)
        merged = dict(prior or {})
        merged.update({v["hash"]: v for v in answer.answers.values()})
        if hasattr(self.cache, "cache_put"):
            self.cache.cache_put(batch.identity, merged, project_id=self.project_id)
        else:
            self.cache[batch.identity] = merged

    def finish(self, batch: _Batch, reply: Reply) -> None:
        window = batch.window
        self.persist(batch, reply)
        data = {**batch.known, **reply.answers}
        rows: list[Json] = []
        for frame in window.frames:
            values: dict[str, Any] = {}
            confidence: dict[str, Any] = {}
            hashes = {}
            request_ids = set()
            for key, question in batch.questions.items():
                if question.timestamp_ms != frame.timestamp_ms:
                    continue
                result = data.get(key, {})
                values[question.detector] = probability(result.get("probability"))
                confidence[question.detector] = probability(result.get("confidence"))
                hashes[question.detector] = question.fingerprint
                if result.get("request_id"):
                    request_ids.add(result["request_id"])
            if any(v is not None for v in values.values()) or reply.error == "missing_answers":
                rows.append(
                    {
                        "timestamp_ms": frame.timestamp_ms,
                        "scores": values,
                        "confidence": confidence,
                        "frame_hash": frame.frame_hash,
                        "phash": frame.phash,
                        "task_id": self.task_id,
                        "stage": self.stage,
                        "request_id": ",".join(sorted(request_ids)),
                        "question_hashes": hashes,
                    }
                )
        if data and self.first_result_ms is None:
            self.first_result_ms = round((time.monotonic() - self.started) * 1000)
        self.processed += 1
        self.rows.extend(rows)
        if self.stage == "base":
            self.completed.add(window.interval)
        if reply.error:
            code = reply.error
            self.errors.append(
                {
                    "stage": self.stage,
                    "range_ms": list(window.interval),
                    "code": code,
                    "message": MESSAGES[code],
                }
            )
            if self.stage == "base":
                self.unscanned.append(window.interval)
            if (
                code in STOP_QUEUE
                or code in {"missing_key", "invalid_key", "quota", "temporary", "stale_frame"}
                or (code == "missing_answers" and not reply.answers)
            ):
                self.status = "partial" if self.rows else "blocked"
        self.emit(rows)

    def check_control(self) -> bool:
        if self.cancelled():
            self.status = "cancelled"
        elif self.status == "running" and self.paused():
            self.status = "paused"
        return self.status != "running"

    def phase(
        self,
        windows: Iterable[Window],
        api_key: str | None,
        client: httpx.Client,
        pool: ThreadPoolExecutor,
    ) -> None:
        pending = deque(windows)
        retries: deque[_Batch] = deque()
        active: dict[Future[Reply], _Batch] = {}
        while active or pending or retries:
            # A malformed key or rejected first request must not start a queue.
            parallelism = self.plan.concurrency if self.ready and not retries else 1
            while (
                (pending or retries)
                and not self.check_control()
                and len(active) < parallelism
                and time.monotonic() >= self.blocked_until
            ):
                batch = retries.popleft() if retries else self.load(pending.popleft())
                if not batch.remaining:
                    self.finish(batch, Reply({}))
                    continue
                if self.calls >= self.plan.max_requests:
                    self.finish(batch, Reply({}, error="budget"))
                    continue
                key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY")
                if not key:
                    self.finish(batch, Reply({}, error="missing_key"))
                    break
                if (
                    not isinstance(key, str)
                    or not key.isascii()
                    or len(key) > 1024
                    or any(not 32 < ord(c) < 127 for c in key)
                ):
                    self.finish(batch, Reply({}, error="invalid_key"))
                    break
                try:
                    payload = request_bytes(self.plan, batch.window, batch.remaining)
                except ProviderError:
                    self.finish(batch, Reply({}, error="stale_frame"))
                    break
                if self.check_control():
                    break
                # Reserve a call before dispatch so process crashes or late
                # transport failures cannot reset the approved ceiling.
                self.calls += 1
                self.bytes_sent += len(payload)
                self.images_sent += len(batch.window.inputs)
                self.emit()
                if self.check_control():
                    self.calls -= 1
                    self.bytes_sent -= len(payload)
                    self.images_sent -= len(batch.window.inputs)
                    break
                batch.attempts += 1
                future = pool.submit(send, client, key, payload, batch.remaining, uuid.uuid4().hex)
                active[future] = batch
            if not active:
                if self.check_control():
                    return
                # Poll only while honouring a bounded provider backoff.
                if (delay := self.blocked_until - time.monotonic()) > 0:
                    time.sleep(min(0.1, delay))
                continue
            done, _ = wait(active, timeout=0.1, return_when=FIRST_COMPLETED)
            for future in done:
                batch = active.pop(future)
                reply = future.result()
                if self.cancelled() or self.status == "cancelled":
                    self.status = "cancelled"
                    continue
                self.received += 1
                self.ready = reply.error is None
                if reply.tokens is not None:
                    self.observed_tokens += reply.tokens
                    self.token_responses += 1
                if (
                    reply.error in RETRYABLE
                    and batch.attempts < 3
                    and self.calls < self.plan.max_requests
                    and self.status == "running"
                    and reply.retry_after <= MAX_BACKOFF
                ):
                    delay = max(
                        reply.retry_after,
                        0.25 * (2 ** (batch.attempts - 1)) + random.uniform(0, 0.2),
                    )
                    self.blocked_until = max(self.blocked_until, time.monotonic() + delay)
                    retries.append(batch)
                    continue
                self.finish(batch, reply)

    def run(self, key: str | None, transport: httpx.BaseTransport | None) -> Json:
        self.emit()
        with (
            httpx.Client(
                transport=transport,
                trust_env=False,
                follow_redirects=False,
                limits=httpx.Limits(max_connections=2, max_keepalive_connections=2),
            ) as client,
            ThreadPoolExecutor(max_workers=self.plan.concurrency) as pool,
        ):
            self.phase(self.plan.windows, key, client, pool)
            if not self.check_control():
                extra = _refine_windows(self.plan, self.rows)
                if extra:
                    self.stage = "refine"
                    self.scheduled += len(extra)
                    self.emit()
                    self.phase(extra, key, client, pool)
        # Account for every uncovered base span, including unscheduled work.
        self.unscanned.extend(
            w.interval for w in self.plan.windows if w.interval not in self.completed
        )
        gaps = merge_ranges(self.unscanned)
        if not self.check_control():
            self.status = "partial" if self.errors or gaps else "complete"
        self.emit()
        return {
            "status": self.status,
            "model": MODEL,
            "adapter_version": ADAPTER_VERSION,
            "question_version": QUESTION_VERSION,
            "observations": sorted(self.rows, key=lambda row: row["timestamp_ms"]),
            "usage": {
                "total_input_tokens": self.tokens,
                "requests": self.calls,
                "bytes_sent": self.bytes_sent,
                "images_sent": self.images_sent,
                "observed_input_tokens": self.observed_tokens,
                "cache_hits": self.cache_hits,
                "time_to_first_result_ms": self.first_result_ms,
                "elapsed_ms": round((time.monotonic() - self.started) * 1000),
                "estimated_paid_usd": (
                    None
                    if self.tokens is None
                    else round(
                        self.tokens * float(PRICE["usd_per_million_input_tokens"]) / 1_000_000, 9
                    )
                ),
            },
            "calls": self.calls,
            "tokens": self.tokens,
            "errors": self.errors,
            "unscanned": gaps,
            "checkpoint": self.checkpoint(),
        }


def run_plan(
    plan: Plan,
    *,
    approved_hash: str,
    api_key: str | None = None,
    cache: Any = None,
    project_id: str | None = None,
    resume: Json | None = None,
    on_event: Callable[[Json], None] | None = None,
    cancelled: Signal | None = None,
    paused: Signal | None = None,
    transport: httpx.BaseTransport | None = None,
) -> Json:
    """Submit only the approved plan. Never substitute replay scores.

    Pass a Store-backed mapping plus the last checkpoint when resuming. With
    no mapping, the checkpoint carries the local answer cache itself.
    """
    if (
        not isinstance(approved_hash, str)
        or not approved_hash.isascii()
        or not hmac.compare_digest(plan.plan_hash, approved_hash)
        or not hmac.compare_digest(plan.fingerprint(), approved_hash)
    ):
        raise ProviderError("approval", "Preview this exact plan and approve it before sending.")
    return _Runner(
        plan, resume, cache, project_id, on_event, cancelled or _false, paused or _false
    ).run(api_key, transport)
