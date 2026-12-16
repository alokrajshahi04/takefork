"""Small, bounded three-valued query language; no SQL or Python evaluation."""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import Decimal
from operator import eq, ge, gt, le, lt, ne
from typing import Any

from .models import ObservationLike, Spans, normalized_spans, observations_at_pts

_DURATION = re.compile(r"(\d{1,9}(?:\.\d{1,3})?)(ms|s|m|h)", re.ASCII)
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9]+(?:\.[0-9]+)?|>=|<=|==|!=|[><=()]")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_NUMBER = re.compile(r"(?:0(?:\.\d+)?|1(?:\.0+)?)")
_OPS = {"=": eq, "==": eq, "!=": ne, ">": gt, ">=": ge, "<": lt, "<=": le}
_PRIORITY = {"OR": 1, "AND": 2, "(": 0}


def parse_duration(value: str) -> int:
    """Read explicit non-negative durations without lossy float rounding."""
    match = _DURATION.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise ValueError("Use a duration such as 250ms, 2.5s, 1m or 1h")
    amount, unit = match.groups()
    result = Decimal(amount) * {"ms": 1, "s": 1000, "m": 60000, "h": 3600000}[unit]
    if result != result.to_integral_value():
        raise ValueError("Padding must be a whole number of milliseconds")
    return int(result)


Comparison = tuple[str, str, float]


def _compile(where: str) -> tuple[list[Comparison | str], set[str]]:
    if not isinstance(where, str) or not where.strip() or len(where) > 4096:
        raise ValueError("Expected a nonempty detector query of at most 4096 characters")
    tokens: list[str] = []
    i = 0
    while i < len(where):
        if where[i].isspace():
            i += 1
            continue
        match = _TOKEN.match(where, i)
        if not match:
            raise ValueError(f"Invalid query token at character {i + 1}")
        tokens.append(match.group())
        i = match.end()
    program: list[Comparison | str] = []
    ids: set[str] = set()
    stack: list[str] = []
    i = 0
    operand = True
    while i < len(tokens):
        token = tokens[i]
        if operand and token == "(":
            stack.append(token)
        elif operand:
            if (
                i + 2 >= len(tokens)
                or not _IDENT.fullmatch(token)
                or token.upper() in ("AND", "OR")
                or tokens[i + 1] not in _OPS
                or not _NUMBER.fullmatch(tokens[i + 2])
            ):
                raise ValueError("Expected a detector comparison such as error >= 0.85")
            ids.add(token)
            program.append((token, tokens[i + 1], float(tokens[i + 2])))
            i += 2
            operand = False
        elif token == ")":
            while stack and stack[-1] != "(":
                program.append(stack.pop())
            if not stack:
                raise ValueError("Unmatched closing parenthesis")
            stack.pop()
        elif token.upper() in ("AND", "OR"):
            op = token.upper()
            while stack and _PRIORITY[stack[-1]] >= _PRIORITY[op]:
                program.append(stack.pop())
            stack.append(op)
            operand = True
        else:
            raise ValueError("Expected AND or OR between comparisons")
        i += 1
    if operand or "(" in stack:
        raise ValueError("Incomplete query or missing closing parenthesis")
    return program + list(reversed(stack)), ids


def _matches(program: list[Comparison | str], scores: dict[str, float | None]) -> bool:
    stack: list[bool | None] = []
    for cmd in program:
        if isinstance(cmd, tuple):
            key, op, threshold = cmd
            value = scores.get(key)
            stack.append(None if value is None else _OPS[op](value, threshold))
        else:
            right, left = stack.pop(), stack.pop()
            if cmd == "AND":
                result = (
                    False if False in (left, right) else (None if None in (left, right) else True)
                )
            else:
                result = (
                    True if True in (left, right) else (None if None in (left, right) else False)
                )
            stack.append(result)
    return stack[0] is True


def query(
    observations: Iterable[ObservationLike],
    where: str,
    *,
    duration_ms: int,
    included: Spans | None = None,
    before_ms: int = 0,
    after_ms: int = 0,
    run_id: str = "",
) -> list[dict[str, Any]]:
    """Match at the same PTS, then pad locally, preserving every contributing score."""
    for padding in (before_ms, after_ms):
        if type(padding) is not int or padding < 0:
            raise ValueError("Expected non-negative padding in milliseconds")
    program, ids = _compile(where)
    spans = normalized_spans(duration_ms, included)
    rows = observations_at_pts(observations)
    available = {k for row in rows for k in row.scores}
    if ids - available:
        raise ValueError("Unscored detector(s): " + ", ".join(sorted(ids - available)))
    results: list[dict[str, Any]] = []
    index = 0
    for row in rows:
        t = row.timestamp_ms
        while index < len(spans) and spans[index][1] <= t:
            index += 1
        if index == len(spans):
            break
        lo, hi = spans[index]
        if t < lo or not _matches(program, row.scores):
            continue
        start, end = max(lo, t - before_ms), min(hi, t + max(1, after_ms))
        run = run_id or row.run_id
        hit = {"timestamp_ms": t, "scores": {k: row.scores.get(k) for k in sorted(ids)}}
        if results and start < results[-1]["end_ms"] and run == results[-1]["run_id"]:
            results[-1]["end_ms"] = max(results[-1]["end_ms"], end)
            results[-1]["matches"].append(hit)
        else:
            results.append({"start_ms": start, "end_ms": end, "run_id": run, "matches": [hit]})
    return results
