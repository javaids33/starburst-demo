"""Checklist and diff over stored bundles, and diffs against a fresh live export (nothing is persisted)."""

from __future__ import annotations

import difflib
from typing import Any

from console_api.core.bundles import providers as sorted_providers
from console_api.core.sqlsafe import validate_ident
from console_api.features.bundle_export import format as fmt
from console_api.features.bundle_export import service as export_service

CONTENT_MAX = 256 * 1024  # bytes of each side returned for the SQL diff view
DIFF_MAX = 512 * 1024  # characters of unified diff text returned per file


class ToolError(Exception):
    """User-facing failure (HTTP 422)."""


class NotFound(Exception):
    """Unknown export id (HTTP 404)."""


async def _stored(ctx: Any, export_id: str) -> tuple[dict[str, Any], dict[str, bytes]]:
    try:
        blob, _ = await export_service.get_blob(ctx, export_id)
    except export_service.NotFound as e:
        raise NotFound(export_id) from e
    try:
        return fmt.read(blob)
    except fmt.BundleFormatError as e:
        raise ToolError(f"stored bundle is not readable: {e}") from e


def secret_refs(files: dict[str, bytes]) -> dict[str, set[str]]:
    """Every {"$secret_ref": ...} in the bundle, mapped to the files that reference it."""
    refs: dict[str, set[str]] = {}
    for path, data in files.items():
        for ref in fmt.find_secret_refs(path, data):
            refs.setdefault(ref, set()).add(path)
    return refs


def build_checklist(export_id: str, manifest: dict[str, Any], files: dict[str, bytes]) -> dict[str, Any]:
    """Per-provider item counts plus every secret the carrier media must hold (manifest and scanned refs)."""
    provider_ids = [
        p["id"] for p in manifest.get("providers") or [] if isinstance(p, dict) and isinstance(p.get("id"), str)
    ]
    counts: dict[str, int] = {}
    for f in manifest.get("files") or []:
        if isinstance(f, dict) and isinstance(f.get("path"), str):
            pid = f["path"].split("/", 1)[0]
            counts[pid] = counts.get(pid, 0) + 1
    order = provider_ids + sorted(p for p in counts if p not in provider_ids)
    items = [{"provider": pid, "files": counts.get(pid, 0)} for pid in order]

    scanned = secret_refs(files)
    listed = {str(r) for r in manifest.get("required_secrets") or []}
    refs = sorted(listed | set(scanned))
    secrets = []
    for ref in refs:
        scope, _, key = ref.partition(".")
        secrets.append(
            {
                "ref": ref,
                "scope": scope,
                "key": key,
                "files": sorted(scanned.get(ref, set())),
                "in_manifest": ref in listed,
            }
        )
    return {
        "export_id": export_id,
        "source_env": manifest.get("source_env"),
        "created_at": manifest.get("created_at"),
        "trino_version": manifest.get("trino_version"),
        "signed": bool(manifest.get("signature")),
        "total_items": sum(i["files"] for i in items),
        "items": items,
        "required_secrets": refs,
        "secrets": secrets,
    }


async def checklist(ctx: Any, export_id: str) -> dict[str, Any]:
    manifest, files = await _stored(ctx, export_id)
    return build_checklist(export_id, manifest, files)


def _clean_live(raw: dict[str, Any]) -> dict[str, Any]:
    try:
        catalogs = sorted({validate_ident(str(c)).lower() for c in raw.get("catalogs") or []})
        schemas: set[str] = set()
        for s in raw.get("schemas") or []:
            parts = str(s).split(".")
            if len(parts) != 2:
                raise ToolError(f"schema must be catalog.schema: {s}")
            schemas.add(".".join(validate_ident(p).lower() for p in parts))
    except ValueError as e:
        raise ToolError(str(e)) from e
    return {
        "catalogs": catalogs,
        "schemas": sorted(schemas),
        "providers": sorted({str(p) for p in raw.get("providers") or []}),
    }


async def live_files(ctx: Any, raw: dict[str, Any]) -> dict[str, bytes]:
    """Run the bundle providers' export() in memory, the same way bundle_export does, without storing anything."""
    sel = _clean_live(raw)
    available = {p.id: p for p in sorted_providers(ctx.registry)}
    unknown = [p for p in sel["providers"] if p not in available]
    if unknown:
        raise ToolError(f"unknown providers: {', '.join(unknown)}")
    chosen = [available[p] for p in sel["providers"]] if sel["providers"] else list(available.values())
    chosen.sort(key=lambda p: (p.order, p.id))
    files: dict[str, bytes] = {}
    for p in chosen:
        try:
            produced = await p.export(ctx, sel)
        except Exception as e:  # noqa: BLE001
            ctx.log.exception("bundle_tools: provider %s failed", p.id)
            raise ToolError(f"provider {p.id} failed: {e}") from e
        for bf in produced:
            content = bf.content if isinstance(bf.content, bytes) else str(bf.content).encode("utf-8")
            if not bf.path.startswith(f"{p.id}/") or not fmt.safe_path(bf.path):
                raise ToolError(f"provider {p.id} produced an invalid path: {bf.path}")
            if bf.path in files:
                raise ToolError(f"duplicate path {bf.path}")
            files[bf.path] = content.replace(b"\r\n", b"\n")
    return files


async def _side(ctx: Any, side: dict[str, Any]) -> tuple[str, dict[str, bytes]]:
    has_id = bool(side.get("export_id"))
    has_live = side.get("live") is not None
    if has_id == has_live:
        raise ToolError("each side needs exactly one of export_id or live")
    if has_id:
        _, files = await _stored(ctx, str(side["export_id"]))
        return str(side["export_id"]), files
    return f"live:{ctx.settings.env}", await live_files(ctx, side["live"])


def _text(data: bytes) -> str:
    return data.decode("utf-8", "replace")


def _preview(data: bytes | None) -> tuple[str | None, bool]:
    if data is None:
        return None, False
    return _text(data[:CONTENT_MAX]), len(data) > CONTENT_MAX


def unified_diff(path: str, left: bytes | None, right: bytes | None) -> str:
    a = _text(left or b"").splitlines(keepends=True)
    b = _text(right or b"").splitlines(keepends=True)
    fromfile = f"a/{path}" if left is not None else "/dev/null"
    tofile = f"b/{path}" if right is not None else "/dev/null"
    out = "".join(difflib.unified_diff(a, b, fromfile=fromfile, tofile=tofile, n=3))
    if len(out) > DIFF_MAX:
        out = out[:DIFF_MAX] + "\n... diff truncated\n"
    return out


def build_diff(left_label: str, left: dict[str, bytes], right_label: str, right: dict[str, bytes]) -> dict[str, Any]:
    summary = {"added": 0, "removed": 0, "changed": 0, "unchanged": 0}
    entries: list[dict[str, Any]] = []
    for path in sorted(set(left) | set(right)):
        lb, rb = left.get(path), right.get(path)
        if lb is None:
            status = "added"
        elif rb is None:
            status = "removed"
        elif lb == rb:
            summary["unchanged"] += 1
            continue
        else:
            status = "changed"
        summary[status] += 1
        lt, lt_trunc = _preview(lb)
        rt, rt_trunc = _preview(rb)
        entries.append(
            {
                "path": path,
                "provider": path.split("/", 1)[0],
                "status": status,
                "left_size": None if lb is None else len(lb),
                "right_size": None if rb is None else len(rb),
                "diff": unified_diff(path, lb, rb),
                "left": lt,
                "right": rt,
                "truncated": lt_trunc or rt_trunc,
            }
        )
    return {"left": left_label, "right": right_label, "summary": summary, "files": entries}


async def diff(ctx: Any, left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    llabel, lfiles = await _side(ctx, left)
    rlabel, rfiles = await _side(ctx, right)
    return build_diff(llabel, lfiles, rlabel, rfiles)
