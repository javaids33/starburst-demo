"""Query source / client-tag conventions."""

from __future__ import annotations

INTERNAL_SOURCE = "console-internal"
RECOGNISED_EXTERNAL = ("team", "app", "job")


def source_for(feature_id: str) -> str:
    return f"console-{feature_id}"


def console_tags(feature_id: str, **kv: object) -> list[str]:
    """['console', 'feature:<id>', 'k:v', ...] (None values skipped, keys sorted)."""
    tags = ["console", f"feature:{feature_id}"]
    for k in sorted(kv):
        if kv[k] is not None:
            tags.append(f"{k}:{kv[k]}")
    return tags


def parse_tags(tags: list[str] | None) -> dict[str, str | bool]:
    """'k:v' -> {k: v}; bare tag -> {tag: True}. First colon splits; later wins."""
    out: dict[str, str | bool] = {}
    for t in tags or []:
        t = t.strip()
        if not t:
            continue
        k, sep, v = t.partition(":")
        out[k] = v if sep else True
    return out
