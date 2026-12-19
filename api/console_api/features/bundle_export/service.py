"""Export orchestration, history storage and the 'bundle_export' registry service."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from console_api.core.bundles import providers as sorted_providers
from console_api.core.sqlsafe import validate_ident

from . import format as fmt
from . import trino_util as tu


class ExportError(Exception):
    """User-facing export failure (HTTP 422)."""


class NotFound(Exception):
    pass


_RESERVED = {"objects", "include_schemas"}
_SCHEMA_PROVIDERS = {"schemas", "ddl", "comments"}


def _selection_for(provider_id: str, sel: dict[str, Any]) -> dict[str, Any]:
    """Catalogs normally expand to all their schemas; with include_schemas=False they only pick definitions."""
    if provider_id in _SCHEMA_PROVIDERS and sel.get("include_schemas") is False:
        return {**sel, "catalogs": []}
    return sel


def _clean_selection(raw: dict[str, Any]) -> dict[str, Any]:
    sel: dict[str, Any] = {
        "catalogs": sorted({validate_ident(str(c)).lower() for c in raw.get("catalogs") or []}),
        "providers": sorted({str(p) for p in raw.get("providers") or []}),
        "schemas": sorted({".".join(tu.check_schema_ref(str(s))) for s in raw.get("schemas") or []}),
    }
    # per-provider filters (e.g. {"managed_mv": [...]}) are passed through for providers that understand them
    for k, v in (raw.get("objects") or {}).items():
        if k not in sel:
            sel[k] = [str(x) for x in v]
    for k, v in raw.items():
        if k not in sel and k not in _RESERVED:
            sel[k] = v
    if raw.get("include_schemas") is False:
        sel["include_schemas"] = False
    return sel


async def _trino_version(ctx: Any) -> str:
    try:
        info = await ctx.trino.rest_get("/v1/info")
        return str((info.get("nodeVersion") or {}).get("version") or "unknown")
    except Exception:  # noqa: BLE001
        return "unknown"


def _guard_secrets(ctx: Any, files: dict[str, bytes], key: str | None) -> None:
    """Refuse to ship a bundle that contains the platform secret or the bundle signing key verbatim."""
    needles = [s.encode() for s in (ctx.settings.secret_key, key) if s]
    for path, data in files.items():
        for n in needles:
            if n in data:
                raise ExportError(f"{path} contains secret material; refusing to export")


async def create_export(ctx: Any, selection: dict[str, Any], actor: str) -> dict[str, Any]:
    try:
        sel = _clean_selection(selection)
    except ValueError as e:
        raise ExportError(str(e)) from e
    available = {p.id: p for p in sorted_providers(ctx.registry)}
    unknown = [p for p in sel["providers"] if p not in available]
    if unknown:
        raise ExportError(f"unknown providers: {', '.join(unknown)}")
    chosen = [available[p] for p in sel["providers"]] if sel["providers"] else list(available.values())
    chosen.sort(key=lambda p: (p.order, p.id))

    files: dict[str, bytes] = {}
    for p in chosen:
        try:
            produced = await p.export(ctx, _selection_for(p.id, sel))
        except Exception as e:  # noqa: BLE001
            ctx.log.exception("bundle_export: provider %s failed", p.id)
            raise ExportError(f"provider {p.id} failed: {e}") from e
        for bf in produced:
            content = bf.content if isinstance(bf.content, bytes) else str(bf.content).encode("utf-8")
            if not bf.path.startswith(f"{p.id}/"):
                raise ExportError(f"provider {p.id} produced path outside its prefix: {bf.path}")
            if bf.path in files:
                raise ExportError(f"duplicate path {bf.path}")
            files[bf.path] = content.replace(b"\r\n", b"\n")

    key = fmt.bundle_key()
    _guard_secrets(ctx, files, key)
    secrets: set[str] = set()
    for path, data in files.items():
        secrets |= fmt.find_secret_refs(path, data)
    data, manifest = fmt.build(
        files,
        source_env=ctx.settings.env,
        created_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        trino_version=await _trino_version(ctx),
        selection=sel,
        providers=[{"id": p.id, "order": p.order} for p in chosen],
        required_secrets=sorted(secrets),
        key=key,
    )
    export_id = uuid.uuid4()
    digest = fmt.sha256_hex(data)
    await ctx.db.execute(
        "INSERT INTO bundle_export_history (id, selection, sha256, size, signed, actor, blob) "
        "VALUES (%s, %s::jsonb, %s, %s, %s, %s, %s)",
        export_id, json.dumps(sel), digest, len(data), bool(manifest["signature"]), actor, data,
    )
    return {
        "id": str(export_id),
        "files": manifest["files"],
        "required_secrets": manifest["required_secrets"],
        "sha256": digest,
        "size": len(data),
        "signed": bool(manifest["signature"]),
        "created_at": manifest["created_at"],
        "source_env": manifest["source_env"],
    }


def _iso(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


async def list_exports(ctx: Any, limit: int = 100) -> list[dict[str, Any]]:
    rows = await ctx.db.fetch(
        "SELECT id, created_at, selection, sha256, size, signed, actor FROM bundle_export_history "
        "ORDER BY created_at DESC, id LIMIT %s",
        limit,
    )
    return [{**r, "id": str(r["id"]), "created_at": _iso(r["created_at"])} for r in rows]


async def get_blob(ctx: Any, export_id: str) -> tuple[bytes, dict[str, Any]]:
    try:
        uid = uuid.UUID(export_id)
    except ValueError as e:
        raise NotFound(export_id) from e
    row = await ctx.db.fetchrow(
        "SELECT id, created_at, sha256, blob FROM bundle_export_history WHERE id = %s", uid
    )
    if not row:
        raise NotFound(export_id)
    return bytes(row["blob"]), row


class BundleExportService:
    """Registry service 'bundle_export': verify(zip_bytes, key)."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    def verify(self, zip_bytes: bytes, key: str | None = None) -> list[str]:
        return fmt.verify(zip_bytes, key)
