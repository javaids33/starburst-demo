"""Import orchestration: verify, plan (zero DDL), secrets, ordered idempotent apply, remote push."""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime
from typing import Any

import httpx

from console_api.core.bundles import ApplyResult, PlanItem
from console_api.core.comments import strip_tail
from console_api.core.sqlsafe import quote_ident, sql_literal
from console_api.features.bundle_export import format as fmt

from .norm import normalize_ddl, parse_comment

SOURCE = "console-bundle_import"
MAX_BUNDLE_BYTES = 128 * 1024 * 1024
REMOTE_PATH = "/api/v1/bundle_import/plans"
REMOTE_TIMEOUT_S = 120.0


class ImportError_(Exception):
    status = 400

    def __init__(self, message: str, status: int | None = None, errors: list[str] | None = None) -> None:
        super().__init__(message)
        if status:
            self.status = status
        self.errors = errors or []


def http_client() -> httpx.AsyncClient:
    """Factory for the push client (tests replace it)."""
    return httpx.AsyncClient(timeout=REMOTE_TIMEOUT_S)


def _iso(v: Any) -> Any:
    return v.isoformat() if isinstance(v, datetime) else v


# ------------------------------------------------------------------ verification


def verify_bundle(data: bytes) -> tuple[dict[str, Any], dict[str, bytes], list[str]]:
    """(manifest, files, warnings). Raises ImportError_(400) on any tamper / structure error (no plan is created)."""
    if len(data) > MAX_BUNDLE_BYTES:
        raise ImportError_("bundle too large", 413)
    key = fmt.bundle_key()
    errors = fmt.verify(data, key)
    warnings: list[str] = []
    if not key:
        # no key configured: a signature cannot be checked, but digests still were
        unverifiable = [e for e in errors if e == "bundle is signed but no verification key is configured"]
        if unverifiable:
            errors = [e for e in errors if e not in unverifiable]
            warnings.append("bundle is signed but CONSOLE_BUNDLE_KEY is not set; signature not verified")
    if errors:
        raise ImportError_("bundle verification failed", 400, errors)
    manifest, files = fmt.read(data)
    return manifest, files, warnings


# ------------------------------------------------------------------ planning


async def _q(ctx: Any, sql: str) -> list[list[Any]]:
    return (await ctx.trino.execute_checked(sql, source=SOURCE)).rows


async def _live_ddl(ctx: Any, name: str, kind: str) -> str | None:
    ref = ".".join(quote_ident(p) for p in name.split("."))
    stmts = ["SHOW CREATE VIEW"] if kind == "view" else ["SHOW CREATE TABLE", "SHOW CREATE MATERIALIZED VIEW"]
    for head in stmts:
        try:
            rows = await _q(ctx, f"{head} {ref}")
        except Exception:  # noqa: BLE001
            continue
        if rows:
            return str(rows[0][0])
    return None


async def _refine_ddl(ctx: Any, item: PlanItem) -> None:
    """Existing objects: identical -> noop; different -> conflict (existing objects are never altered)."""
    if item.action != "noop" or not item.payload.get("sql"):
        return
    live = await _live_ddl(ctx, item.name, item.kind)
    if live is None:
        return
    want = normalize_ddl(";\n".join(item.payload["sql"]))
    if normalize_ddl(live) == want:
        item.summary = "identical"
    else:
        item.action = "conflict"
        item.summary = "exists with a different definition; existing objects are never altered"


async def _refine_comments(ctx: Any, item: PlanItem) -> None:
    if item.action != "update":
        return
    parsed = [parse_comment(s) for s in item.payload.get("sql") or []]
    if not parsed or any(p is None for p in parsed):
        return
    cache: dict[tuple[str, str, str], tuple[str | None, dict[str, str | None]]] = {}
    for kind, path, text in parsed:  # type: ignore[misc]
        c, s, n = path[:3]
        if (c, s, n) not in cache:
            trows = await _q(
                ctx,
                "SELECT comment FROM system.metadata.table_comments "
                f"WHERE catalog_name = {sql_literal(c)} AND schema_name = {sql_literal(s)} "
                f"AND table_name = {sql_literal(n)}",
            )
            crows = await _q(
                ctx,
                f"SELECT column_name, comment FROM {quote_ident(c)}.information_schema.columns "
                f"WHERE table_schema = {sql_literal(s)} AND table_name = {sql_literal(n)}",
            )
            cache[(c, s, n)] = (
                trows[0][0] if trows else None,
                {str(r[0]).lower(): r[1] for r in crows},
            )
        tcomment, cols = cache[(c, s, n)]
        live = cols.get(path[3]) if kind == "column" else tcomment
        if strip_tail(live) != text:
            return
    item.action = "noop"
    item.summary = "comments identical"


async def _refine(ctx: Any, item: PlanItem) -> None:
    try:
        if item.provider == "ddl":
            await _refine_ddl(ctx, item)
        elif item.provider == "comments":
            await _refine_comments(ctx, item)
    except Exception:  # noqa: BLE001 - refinement is best effort; the provider's own action stands
        ctx.log.warning("bundle_import: refine failed for %s", item.item_id, exc_info=True)


def _store_item(order: int, it: PlanItem, seen: set[str]) -> dict[str, Any]:
    iid = it.item_id if it.item_id not in seen else f"{it.provider}:{it.item_id}"
    seen.add(iid)
    base = it.action
    if base == "blocked" and it.needs_secrets:
        base = "create"  # blocked only on secrets: becomes actionable once they are supplied
    return {
        "item_id": iid,
        "provider_item_id": it.item_id,
        "provider": it.provider,
        "kind": it.kind,
        "name": it.name,
        "base_action": base,
        "summary": it.summary,
        "warnings": list(it.warnings),
        "payload": it.payload,
        "needs_secrets": sorted(set(it.needs_secrets)),
        "order": order,
    }


def _provider_list(manifest: dict[str, Any], files: dict[str, bytes]) -> list[tuple[int, str]]:
    out: dict[str, int] = {}
    for p in manifest.get("providers") or []:
        if isinstance(p, dict) and isinstance(p.get("id"), str):
            out[p["id"]] = int(p.get("order") or 1000)
    for path in files:
        pid = path.split("/", 1)[0]
        out.setdefault(pid, 1000)
    return sorted((o, pid) for pid, o in out.items())


def order_ddl(planned: list[PlanItem]) -> list[PlanItem]:
    """Apply order for ddl items: tables first, then views after the views they read (stable otherwise)."""
    base = [i for i in planned if i.kind != "view"]
    views = [i for i in planned if i.kind == "view"]
    text = {id(v): " ".join(v.payload.get("sql") or []).lower() for v in views}

    def short(v: PlanItem) -> str:
        return v.name.rsplit(".", 1)[-1].lower()

    def deps(v: PlanItem) -> list[PlanItem]:
        return [o for o in views if o is not v and re.search(rf"(?<![\w]){re.escape(short(o))}(?![\w])", text[id(v)])]

    out: list[PlanItem] = []
    done: set[int] = set()
    visiting: set[int] = set()

    def visit(v: PlanItem) -> None:
        if id(v) in done or id(v) in visiting:
            return
        visiting.add(id(v))
        for d in deps(v):
            visit(d)
        visiting.discard(id(v))
        done.add(id(v))
        out.append(v)

    for v in views:
        visit(v)
    return [*base, *out]


async def build_items(ctx: Any, manifest: dict[str, Any], files: dict[str, bytes]) -> list[dict[str, Any]]:
    """Run every provider's plan() in provider order. Read-only: no DDL is executed."""
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for _order, pid in _provider_list(manifest, files):
        provider = ctx.registry.get("bundle_provider", pid)
        if provider is None:
            it = PlanItem(f"{pid}/", pid, "provider", pid, "conflict", summary="provider not installed")
            items.append(_store_item(len(items), it, seen))
            continue
        sub = {p: d for p, d in files.items() if p.startswith(f"{pid}/")}
        try:
            planned = await provider.plan(ctx, sub)
        except Exception as e:  # noqa: BLE001
            ctx.log.warning("bundle_import: provider %s plan failed", pid, exc_info=True)
            it = PlanItem(f"{pid}/", pid, "provider", pid, "conflict", summary=f"plan failed: {e}")
            items.append(_store_item(len(items), it, seen))
            continue
        if pid == "ddl":
            planned = order_ddl(list(planned))
        for it in planned:
            await _refine(ctx, it)
            items.append(_store_item(len(items), it, seen))
    return items


async def create_plan(ctx: Any, data: bytes, actor: str) -> dict[str, Any]:
    manifest, files, warns = verify_bundle(data)
    items = await build_items(ctx, manifest, files)
    plan_id = uuid.uuid4()
    await ctx.db.execute(
        "INSERT INTO bundle_import_plans (id, bundle_sha, source_env, status, actor, items, blob) "
        "VALUES (%s, %s, %s, 'planned', %s, %s::jsonb, %s)",
        plan_id,
        fmt.sha256_hex(data),
        manifest.get("source_env"),
        actor,
        json.dumps(items),
        data,
    )
    view = await get_plan(ctx, str(plan_id))
    view["warnings"] = warns
    return view


async def replan(ctx: Any, plan_id: str) -> dict[str, Any]:
    row = await _row(ctx, plan_id)
    blob = await ctx.db.fetchrow("SELECT blob FROM bundle_import_plans WHERE id = %s", row["id"])
    manifest, files = fmt.read(bytes(blob["blob"]))
    items = await build_items(ctx, manifest, files)
    await ctx.db.execute("UPDATE bundle_import_plans SET items = %s::jsonb WHERE id = %s", json.dumps(items), row["id"])
    return await get_plan(ctx, plan_id)


# ------------------------------------------------------------------ reads


async def _row(ctx: Any, plan_id: str) -> dict[str, Any]:
    try:
        uid = uuid.UUID(plan_id)
    except ValueError as e:
        raise ImportError_("plan not found", 404) from e
    row = await ctx.db.fetchrow(
        "SELECT id, bundle_sha, source_env, created_at, status, actor, items FROM bundle_import_plans WHERE id = %s",
        uid,
    )
    if not row:
        raise ImportError_("plan not found", 404)
    if isinstance(row["items"], str):
        row = {**row, "items": json.loads(row["items"])}
    return row


async def _present_refs(ctx: Any, refs: set[str]) -> set[str]:
    svc = ctx.registry.service("catalogs_admin")
    if svc is None:
        return set()
    return {r for r in sorted(refs) if await svc.has_secret_ref(r)}


def effective(item: dict[str, Any], present: set[str]) -> dict[str, Any]:
    missing = [r for r in item["needs_secrets"] if r not in present]
    out = {k: v for k, v in item.items() if k != "base_action"}
    out["base_action"] = item["base_action"]
    out["missing_secrets"] = missing
    if missing:
        out["action"] = "blocked"
        out["warnings"] = [*item["warnings"], "missing secrets: " + ", ".join(missing)]
    else:
        out["action"] = item["base_action"]
    return out


async def get_plan(ctx: Any, plan_id: str) -> dict[str, Any]:
    row = await _row(ctx, plan_id)
    stored = row["items"]
    refs = {r for it in stored for r in it["needs_secrets"]}
    present = await _present_refs(ctx, refs)
    items = [effective(it, present) for it in stored]
    counts: dict[str, int] = {}
    for it in items:
        counts[it["action"]] = counts.get(it["action"], 0) + 1
    return {
        "id": str(row["id"]),
        "bundle_sha": row["bundle_sha"],
        "source_env": row["source_env"],
        "created_at": _iso(row["created_at"]),
        "status": row["status"],
        "actor": row["actor"],
        "items": items,
        "total": len(items),
        "counts": counts,
        "secrets": [{"ref": r, "present": r in present} for r in sorted(refs)],
    }


async def list_plans(ctx: Any, limit: int = 100) -> list[dict[str, Any]]:
    rows = await ctx.db.fetch(
        "SELECT id, bundle_sha, source_env, created_at, status, actor FROM bundle_import_plans "
        "ORDER BY created_at DESC, id LIMIT %s",
        limit,
    )
    return [{**r, "id": str(r["id"]), "created_at": _iso(r["created_at"])} for r in rows]


async def get_results(ctx: Any, plan_id: str) -> list[dict[str, Any]]:
    row = await _row(ctx, plan_id)
    rows = await ctx.db.fetch(
        "SELECT item_id, status, sql, error, ts FROM bundle_import_results WHERE plan_id = %s ORDER BY ts, item_id",
        row["id"],
    )
    out = []
    for r in rows:
        sql = json.loads(r["sql"]) if isinstance(r["sql"], str) else r["sql"]
        out.append({**r, "sql": sql, "ts": _iso(r["ts"])})
    return out


# ------------------------------------------------------------------ secrets


async def store_secrets(ctx: Any, plan_id: str, values: dict[str, str]) -> dict[str, Any]:
    row = await _row(ctx, plan_id)
    known = {r for it in row["items"] for r in it["needs_secrets"]}
    unknown = sorted(set(values) - known)
    if unknown:
        raise ImportError_("secrets not required by this plan: " + ", ".join(unknown), 422)
    svc = ctx.registry.service("catalogs_admin")
    if svc is None:
        raise ImportError_("catalogs_admin is not installed; cannot store secrets", 503)
    for ref, value in sorted(values.items()):
        if not isinstance(value, str) or not value:
            raise ImportError_(f"empty value for {ref}", 422)
        await svc.store_secret(ref, value)
    present = await _present_refs(ctx, known)
    return {"stored": sorted(values), "missing": sorted(known - present)}


# ------------------------------------------------------------------ apply


def _as_plan_item(it: dict[str, Any]) -> PlanItem:
    return PlanItem(
        item_id=it["provider_item_id"],
        provider=it["provider"],
        kind=it["kind"],
        name=it["name"],
        action=it["action"],
        summary=it["summary"],
        warnings=list(it["warnings"]),
        payload=it["payload"],
        needs_secrets=list(it["needs_secrets"]),
    )


async def _record(
    ctx: Any, plan_id: uuid.UUID, item_id: str, status: str, sql: list[str], error: str | None
) -> dict[str, Any]:
    await ctx.db.execute(
        "INSERT INTO bundle_import_results (plan_id, item_id, status, sql, error, ts) "
        "VALUES (%s, %s, %s, %s::jsonb, %s, now()) "
        "ON CONFLICT (plan_id, item_id) DO UPDATE SET status = EXCLUDED.status, sql = EXCLUDED.sql, "
        "error = EXCLUDED.error, ts = EXCLUDED.ts",
        plan_id,
        item_id,
        status,
        json.dumps(sql),
        error,
    )
    return {"item_id": item_id, "status": status, "sql": sql, "error": error}


async def apply_plan(ctx: Any, plan_id: str, item_ids: list[str], on_conflict: str) -> dict[str, Any]:
    if on_conflict not in ("skip", "fail"):
        raise ImportError_("on_conflict must be skip or fail", 422)
    row = await _row(ctx, plan_id)
    stored = row["items"]
    by_id = {it["item_id"]: it for it in stored}
    unknown = [i for i in item_ids if i not in by_id]
    if unknown:
        raise ImportError_("unknown item ids: " + ", ".join(unknown), 422)
    chosen = set(item_ids) if item_ids else set(by_id)
    claimed = await ctx.db.execute(
        "UPDATE bundle_import_plans SET status = 'applying' WHERE id = %s AND status <> 'applying'", row["id"]
    )
    if not claimed:
        raise ImportError_("plan is being applied", 409)
    refs = {r for it in stored for r in it["needs_secrets"]}
    results: list[dict[str, Any]] = []
    failed = False
    try:
        present = await _present_refs(ctx, refs)
        # ordered by provider order, then plan order (item "order" is already provider-ordered)
        for raw in sorted((by_id[i] for i in chosen), key=lambda x: x["order"]):
            it = effective(raw, present)
            if failed:
                results.append(
                    await _record(ctx, row["id"], it["item_id"], "skipped", [], "not run: an earlier item failed")
                )
                continue
            act = it["action"]
            if act == "noop":
                results.append(await _record(ctx, row["id"], it["item_id"], "skipped", [], "noop"))
            elif act == "blocked":
                msg = "blocked: " + (
                    "missing secrets " + ", ".join(it["missing_secrets"])
                    if it["missing_secrets"]
                    else "; ".join(it["warnings"]) or "blocked"
                )
                results.append(await _record(ctx, row["id"], it["item_id"], "skipped", [], msg))
            elif act == "conflict":
                if on_conflict == "fail":
                    failed = True
                    results.append(
                        await _record(ctx, row["id"], it["item_id"], "failed", [], f"conflict: {it['summary']}")
                    )
                else:
                    results.append(
                        await _record(ctx, row["id"], it["item_id"], "skipped", [], f"conflict: {it['summary']}")
                    )
            else:
                provider = ctx.registry.get("bundle_provider", it["provider"])
                if provider is None:
                    failed = True
                    results.append(await _record(ctx, row["id"], it["item_id"], "failed", [], "provider not installed"))
                    continue
                try:
                    res: ApplyResult = await provider.apply(ctx, _as_plan_item(it))
                except Exception as e:  # noqa: BLE001
                    ctx.log.warning("bundle_import: apply %s failed", it["item_id"], exc_info=True)
                    res = ApplyResult("failed", str(e))
                if res.status == "failed":
                    failed = True
                results.append(
                    await _record(ctx, row["id"], it["item_id"], res.status, list(res.sql), res.message or None)
                )
    finally:
        status = "failed" if failed else "applied"
        await ctx.db.execute("UPDATE bundle_import_plans SET status = %s WHERE id = %s", status, row["id"])
    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"status": status, "results": results, "counts": counts}


# ------------------------------------------------------------------ push


async def push(ctx: Any, export_id: str, env: str, actor: str) -> dict[str, Any]:
    from console_api.features.bundle_export import service as export_service

    envs = ctx.registry.service("environments")
    if envs is None:
        raise ImportError_("environments is not installed", 503)
    row = await envs.get(env)
    if row is None:
        raise ImportError_(f"environment {env!r} not found", 404)
    if row.get("is_local"):
        raise ImportError_("cannot push to the local environment", 422)
    if row.get("air_gapped"):
        raise ImportError_(f"environment {env!r} is air-gapped; download the bundle and import it there", 409)
    if not row.get("api_url"):
        raise ImportError_(f"environment {env!r} has no api_url", 422)
    headers = {"Accept": "application/json", "X-Console-User": actor}
    if row.get("token_env"):
        token = os.environ.get(str(row["token_env"]))
        if not token:
            raise ImportError_(f"token variable {row['token_env']} is not set", 422)
        headers["Authorization"] = f"Bearer {token}"
    try:
        blob, _ = await export_service.get_blob(ctx, export_id)
    except export_service.NotFound as e:
        raise ImportError_("export not found", 404) from e
    url = str(row["api_url"]).rstrip("/") + REMOTE_PATH
    try:
        async with http_client() as http:
            r = await http.post(url, headers=headers, files={"file": ("bundle.tcbundle", blob, "application/zip")})
    except httpx.HTTPError as e:
        raise ImportError_(f"remote unreachable: {type(e).__name__}", 502) from e
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 300:
        detail = body.get("detail") if isinstance(body, dict) else None
        raise ImportError_(f"remote rejected the bundle (HTTP {r.status_code}): {json.dumps(detail)[:500]}", 502)
    plan_id = body.get("id") if isinstance(body, dict) else None
    return {"env": env, "remote_plan_id": plan_id, "remote_url": str(row["api_url"]).rstrip("/"), "plan": body}
