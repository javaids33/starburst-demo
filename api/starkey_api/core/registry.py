"""Cross-feature registry. Register in `on_startup` only; resolve lazily at call time; handle None.

Kinds:
- service          keyed by feature id (see the Registry index in docs/features/api_core.md)
- schedule_target  async fn(ctx, target_id, params, trigger) -> run_id (must lead to exactly one run.finished)
- job_action       async fn(ctx, args, run) -> dict
- bundle_provider  object implementing core.bundles.BundleProvider
- authz            async fn(user, action, resource) -> bool
- authn            async fn(request) -> user (str, or {"user": str, "roles": [...]})
"""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger("starkey.registry")

KINDS = frozenset({"service", "schedule_target", "job_action", "bundle_provider", "authz", "authn"})


class Registry:
    def __init__(self) -> None:
        self._items: dict[str, dict[str, Any]] = {k: {} for k in KINDS}

    def register(self, kind: str, name: str, obj: Any) -> None:
        if kind not in KINDS:
            raise ValueError(f"unknown registry kind {kind!r}; expected one of {sorted(KINDS)}")
        if not name:
            raise ValueError("registry name must be non-empty")
        bucket = self._items[kind]
        if name in bucket and bucket[name] is not obj:
            log.warning("registry %s/%s re-registered; replacing previous entry", kind, name)
        bucket[name] = obj

    def unregister(self, kind: str, name: str) -> None:
        self._items.get(kind, {}).pop(name, None)

    def get(self, kind: str, name: str) -> Any | None:
        return self._items.get(kind, {}).get(name)

    def all(self, kind: str) -> dict[str, Any]:
        return dict(self._items.get(kind, {}))

    def service(self, name: str) -> Any | None:
        """Shorthand for get('service', name)."""
        return self.get("service", name)

    def names(self) -> dict[str, list[str]]:
        return {k: sorted(v) for k, v in self._items.items() if v}
