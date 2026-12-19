"""COMMENT tail format (FROZEN): ' [starkey:{json}]' at the end, JSON with sorted keys."""

from __future__ import annotations

import json
import re

_TAIL = re.compile(r"\s?\[starkey:(\{.*\})\]\s*$", re.S)


def split_tail(comment: str | None) -> tuple[str, dict]:
    if not comment:
        return "", {}
    m = _TAIL.search(comment)
    if not m:
        return comment, {}
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return comment, {}
    if not isinstance(data, dict):
        return comment, {}
    return comment[: m.start()], data


def strip_tail(comment: str | None) -> str:
    return split_tail(comment)[0]


def merge_tail(comment: str | None, patch: dict, remove: tuple[str, ...] | list[str] = ()) -> str:
    text, data = split_tail(comment)
    data = dict(data)
    for k, v in patch.items():
        if v is None:
            data.pop(k, None)
        else:
            data[k] = v
    for k in remove:
        data.pop(k, None)
    if not data:
        return text
    tail = "[starkey:" + json.dumps(data, sort_keys=True, separators=(",", ":")) + "]"
    return f"{text} {tail}" if text else tail
