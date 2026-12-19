"""Bundle (export/import) provider contract.

A provider is registered with `ctx.registry.register("bundle_provider", <id>, provider)` in on_startup.

Provider rules: reference other objects by NAME, never surrogate ids; skip generated objects (their owner
regenerates them); strip every `[console:...]` comment tail; never export secrets (emit
`{"$secret_ref": "<scope>.<key>"}` and list it in PlanItem.needs_secrets); deterministic output
(sorted keys, LF, indent 2) -> use `dump_json`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

PlanAction = Literal["create", "update", "noop", "conflict", "blocked"]
ApplyStatus = Literal["ok", "failed", "skipped"]

# FROZEN provider order (lower runs first on apply).
PROVIDER_ORDER: dict[str, int] = {
    "catalogs": 10,
    "teams": 15,
    "workflow_rbac": 16,
    "schemas": 20,
    "ddl": 30,
    "comments": 35,
    "jobs": 40,
    "managed_mv": 45,
    "dags": 50,
    "schedules": 55,
    "business_logic": 60,
    "quality_checks": 65,
    "freshness_sla": 66,
    "gov_tags_export": 70,
    "notify": 80,
}


@dataclass
class BundleFile:
    path: str  # '<provider id>/...'
    content: bytes


@dataclass
class PlanItem:
    item_id: str
    provider: str
    kind: str
    name: str
    action: PlanAction
    summary: str = ""
    warnings: list[str] = field(default_factory=list)
    payload: dict[str, Any] = field(default_factory=dict)
    needs_secrets: list[str] = field(default_factory=list)


@dataclass
class ApplyResult:
    status: ApplyStatus
    message: str = ""
    sql: list[str] = field(default_factory=list)


@runtime_checkable
class BundleProvider(Protocol):
    id: str
    order: int

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        """Files for the selection; every path is prefixed '<id>/'."""
        ...

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        """Diff the bundle files (this provider's '<id>/...' paths) against the live state."""
        ...

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult: ...


def providers(registry: Any) -> list[Any]:
    """Registered bundle providers sorted by (order, id)."""
    items = registry.all("bundle_provider").values()
    return sorted(
        items, key=lambda p: (getattr(p, "order", PROVIDER_ORDER.get(getattr(p, "id", ""), 1000)), getattr(p, "id", ""))
    )


def dump_json(obj: Any) -> bytes:
    """Deterministic JSON: sorted keys, indent 2, LF line endings, trailing newline."""
    return (json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False, default=str) + "\n").encode("utf-8")


def secret_ref(scope: str, key: str) -> dict[str, str]:
    return {"$secret_ref": f"{scope}.{key}"}


def is_secret_ref(value: Any) -> bool:
    return isinstance(value, dict) and set(value) == {"$secret_ref"}


_TAIL_RE = re.compile(r"\s*\[console:\{.*\}\]\s*$", re.DOTALL)


def strip_tail(comment: str | None) -> str | None:
    """Remove a `[console:{...}]` comment tail (delegates to core.comments when available)."""
    if comment is None:
        return None
    try:
        from .comments import strip_tail as _strip  # type: ignore[attr-defined]

        return _strip(comment)
    except ImportError:
        return _TAIL_RE.sub("", comment)
