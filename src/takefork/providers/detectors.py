"""Versioned questions and deliberately small, strict user-supplied check packs."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

QUESTION_VERSION = "visual-v1"
BUILTINS = MappingProxyType(
    {
        "task_start": "Is the initial, actionable UI for this task visible? Reject other forms.",
        "action": "Is there visual evidence the target action has just been attempted? "
        "The button's presence, hover, or a pointer alone is not evidence.",
        "waiting": "Is there a visible pending indicator tied to this action? Ignore decoration.",
        "error": "Is there an explicit failure of this task? Ignore red styling, examples, "
        "prior unrelated notifications, and waiting alone.",
        "success": "Is the requested result visibly confirmed, consistent with the success cue? "
        "A filled form, pending state, or tutorial text is not enough.",
        "reset": "Has the task visibly returned to its starting state after an attempt? "
        "Do not count scrolling, the first idle form, or an unrelated view.",
        "clear": "Is the UI relevant to this task readable and unobstructed?",
    }
)
MAX_EXTRA = 24
MAX_PACK_BYTES = 32768
_NAME = re.compile(r"[a-z][a-z0-9_]{0,47}\Z")
Pack = dict[str, dict[str, Any]]


class ProviderError(ValueError):
    """Only use fixed, non-secret messages for errors crossing the local API."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def clean_text(value: Any, kind: str, limit: int = 500) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or any((ord(c) < 32 and c not in "\n\r\t") or 0xD800 <= ord(c) <= 0xDFFF for c in value)
    ):
        raise ProviderError(
            "invalid_text", f"Supply a non-empty {kind} (at most {limit} characters)."
        )
    return value.strip()


def validate_detectors(raw: Any) -> Pack:
    if not isinstance(raw, Mapping) or len(raw) > MAX_EXTRA:
        raise ProviderError("detectors", f"Specify a map with at most {MAX_EXTRA} custom checks.")
    checked = {}
    for name, entry in raw.items():
        if (
            not isinstance(name, str)
            or not _NAME.fullmatch(name)
            or name in BUILTINS
            or name in {"and", "or", "not"}
        ):
            raise ProviderError("detectors", "Use unique lowercase check IDs, not reserved names.")
        if not isinstance(entry, Mapping) or set(entry) != {"question", "threshold"}:
            raise ProviderError("detectors", "Each check needs only question and threshold.")
        threshold = entry["threshold"]
        if (
            type(threshold) not in (float, int)
            or not 0 <= threshold <= 1
            or not math.isfinite(threshold)
        ):
            raise ProviderError("detectors", "Supply a numeric threshold from 0 to 1.")
        checked[name] = {
            "question": clean_text(entry["question"], "question", 400),
            "threshold": float(threshold),
        }
    return checked


class _PackLoader(yaml.SafeLoader):
    def construct_mapping(self, node: yaml.nodes.MappingNode, deep: bool = False) -> dict[Any, Any]:
        if not isinstance(node, yaml.MappingNode):
            raise ProviderError("detectors", "A map of check IDs is required.")
        # SafeLoader by itself silently accepts repeated keys. Reject aliases and
        # merges too: there is no need for references in this three-level schema.
        seen: set[str] = set()
        for key, _ in node.value:
            if (
                not isinstance(key, yaml.ScalarNode)
                or key.tag != "tag:yaml.org,2002:str"
                or key.value in seen
            ):
                raise ProviderError("detectors", "Check keys must be unique strings.")
            seen.add(key.value)
        return super().construct_mapping(node, deep=deep)


def parse_detectors(data: str | bytes) -> Pack:
    if not isinstance(data, (str, bytes)):
        raise ProviderError("detectors", "Expected a YAML text document.")
    try:
        if len(data if isinstance(data, bytes) else data.encode("utf-8")) > MAX_PACK_BYTES:
            raise ProviderError("detectors", "Detector file exceeds 32 KiB.")
        depth = 0
        for event in yaml.parse(data, Loader=yaml.SafeLoader):
            if isinstance(event, (yaml.events.SequenceStartEvent, yaml.events.AliasEvent)):
                raise ProviderError("detectors", "Detector lists and aliases are unsupported.")
            if isinstance(event, yaml.events.MappingStartEvent):
                depth += 1
                if depth > 3:
                    raise ProviderError("detectors", "Detector file is too deeply nested.")
            elif isinstance(event, yaml.events.MappingEndEvent):
                depth -= 1
        config = yaml.load(data, Loader=_PackLoader)
    except (yaml.YAMLError, UnicodeError, OverflowError, ValueError) as exc:
        if isinstance(exc, ProviderError):
            raise
        raise ProviderError("detectors", "Invalid or unsafe detector YAML.") from None
    if (
        not isinstance(config, dict)
        or set(config) != {"version", "detectors"}
        or type(config["version"]) is not int
        or config["version"] != 1
        or not config["detectors"]
    ):
        raise ProviderError("detectors", "Expected version: 1 and a non-empty detectors map.")
    return validate_detectors(config["detectors"])


def load_detectors(path: Path | str) -> Pack:
    """Trusted CLI file only. A browser must submit content, not a file path."""
    try:
        with Path(path).open("rb") as handle:
            data = handle.read(MAX_PACK_BYTES + 1)
    except (OSError, ValueError):
        raise ProviderError("detectors", "Cannot read the local detector file.") from None
    return parse_detectors(data)
