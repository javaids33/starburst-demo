"""Mirror gov_tags into the COMMENT tail (core.comments) and import existing tails.

Tail keys owned here: the contact fields (owner, team, oncall, support_channel), `sensitivity`, and every other
tag as `tag.<key>`. Any other tail key (managed_mv, last_refreshed, ...) is never touched. Only direct values on
the object are mirrored (no inheritance). Catalogs and schemas cannot be commented on through the REST catalog,
so they are skipped. Export is a no-op when the merged comment equals the current one.
"""

from __future__ import annotations

import logging
from typing import Any

from console_api.core import comments
from console_api.core.sqlsafe import quote_ident, split_fqn, sql_literal

log = logging.getLogger("console.gov_comment_sync")

SOURCE = "console-gov_comment_sync"
INTERNAL = "console-internal"
GLOBAL = "*"
CONTACT_FIELDS = ("owner", "team", "oncall", "support_channel")
TAG_PREFIX = "tag."
SKIP_CATALOGS = frozenset({"system", "jmx"})
MARKER = "[console:"


def is_managed_key(k: str) -> bool:
    return k in CONTACT_FIELDS or k == "sensitivity" or k.startswith(TAG_PREFIX)


def tail_key_for_event(key: str) -> str:
    """tag.changed key -> tail key ('contact.owner' -> 'owner', 'pii' -> 'tag.pii', 'sensitivity' stays)."""
    if key.startswith("contact."):
        return key[len("contact."):]
    return key if key == "sensitivity" else TAG_PREFIX + key


def desired_tail(tags: list[dict[str, Any]], contacts: dict[str, Any] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for f in CONTACT_FIELDS:
        v = (contacts or {}).get(f)
        if v not in (None, ""):
            out[f] = str(v)
    for t in tags:
        v = t.get("value")
        if v in (None, ""):
            continue
        k = t["key"]
        out[k if k == "sensitivity" else TAG_PREFIX + k] = str(v)
    return out


def split_target(fqn: str) -> tuple[str, str, str, str | None]:
    parts = split_fqn(fqn)
    if len(parts) < 3:
        raise ValueError("catalogs and schemas cannot be commented on")
    return parts[0], parts[1], parts[2], (parts[3] if len(parts) == 4 else None)


def enabled_for(fqn: str, rows: dict[str, bool]) -> bool:
    parts = fqn.split(".")
    for i in range(len(parts), 0, -1):
        a = ".".join(parts[:i])
        if a in rows:
            return rows[a]
    return rows.get(GLOBAL, False)


class CommentSync:
    def __init__(self, ctx: Any):
        self.ctx = ctx

    # ------------------------------------------------------------ settings
    @property
    def tags(self) -> Any:
        svc = self.ctx.registry.get("service", "gov_tags")
        if svc is None:
            raise RuntimeError("gov_tags service is not available")
        return svc

    async def settings_map(self) -> dict[str, bool]:
        rows = await self.ctx.db.fetch("SELECT fqn, enabled FROM gov_comment_sync_settings")
        return {r["fqn"]: bool(r["enabled"]) for r in rows}

    async def set_enabled(self, fqn: str | None, enabled: bool, actor: str | None) -> None:
        key = GLOBAL if not fqn else fqn
        if key != GLOBAL:
            key = ".".join(split_fqn(key))
        await self.ctx.db.execute(
            "INSERT INTO gov_comment_sync_settings (fqn, enabled, updated_by, updated_at) VALUES (%s,%s,%s, now()) "
            "ON CONFLICT (fqn) DO UPDATE SET enabled = EXCLUDED.enabled, updated_by = EXCLUDED.updated_by, "
            "updated_at = now()",
            key, enabled, actor,
        )

    # ------------------------------------------------------------ trino reads
    async def _q(self, sql: str, source: str = INTERNAL) -> list[list[Any]]:
        res = await self.ctx.trino.execute_checked(sql, source=source)
        return res.rows

    async def read_comment(self, fqn: str) -> tuple[str | None, str | None]:
        """(kind, comment): kind in table|view for the relation; None kind when the object does not exist."""
        cat, sch, tbl, col = split_target(fqn)
        c, s, t = sql_literal(cat), sql_literal(sch), sql_literal(tbl)
        info = f"{quote_ident(cat)}.information_schema"
        rows = await self._q(
            f"SELECT table_type FROM {info}.tables WHERE table_schema = {s} AND table_name = {t}"
        )
        if not rows:
            return None, None
        kind = "view" if "VIEW" in str(rows[0][0]).upper() else "table"
        if col is None:
            r = await self._q(
                "SELECT comment FROM system.metadata.table_comments "
                f"WHERE catalog_name = {c} AND schema_name = {s} AND table_name = {t}"
            )
            return kind, (r[0][0] if r else None)
        r = await self._q(
            f"SELECT comment FROM {info}.columns WHERE table_schema = {s} AND table_name = {t} "
            f"AND column_name = {sql_literal(col)}"
        )
        if not r:
            return None, None
        return kind, r[0][0]

    async def scan_tails(self, catalogs: list[str]) -> dict[str, dict[str, Any]]:
        """Live scan: fqn -> tail dict for every table/view/column comment carrying a console tail."""
        out: dict[str, dict[str, Any]] = {}
        for cat in catalogs:
            if cat in SKIP_CATALOGS:
                continue
            try:
                for sch, tbl, cm in await self._q(
                    "SELECT schema_name, table_name, comment FROM system.metadata.table_comments "
                    f"WHERE catalog_name = {sql_literal(cat)} AND schema_name <> 'information_schema' "
                    f"AND strpos(comment, {sql_literal(MARKER)}) > 0"
                ):
                    _, tail = comments.split_tail(cm)
                    if tail and "$" not in tbl:
                        out[".".join((cat, sch, tbl)).lower()] = tail
                for sch, tbl, col, cm in await self._q(
                    "SELECT table_schema, table_name, column_name, comment "
                    f"FROM {quote_ident(cat)}.information_schema.columns "
                    f"WHERE table_schema <> 'information_schema' AND strpos(comment, {sql_literal(MARKER)}) > 0"
                ):
                    _, tail = comments.split_tail(cm)
                    if tail and "$" not in tbl:
                        out[".".join((cat, sch, tbl, col)).lower()] = tail
            except Exception:
                log.warning("tail scan failed for catalog %s", cat, exc_info=True)
        return out

    async def scope_catalogs(self, rows: dict[str, bool], known: list[str]) -> list[str]:
        cats = {f.split(".")[0] for f, en in rows.items() if en and f != GLOBAL}
        cats |= {f.split(".")[0] for f in known}
        if rows.get(GLOBAL):
            cats |= {r[0] for r in await self._q("SELECT catalog_name FROM system.metadata.catalogs")}
        return sorted(cats - SKIP_CATALOGS)

    async def known_fqns(self) -> list[str]:
        rows = await self.ctx.db.fetch("SELECT fqn FROM console_public.gov_tags_effective_v")
        return sorted(r["fqn"] for r in rows if len(r["fqn"].split(".")) >= 3)

    # ------------------------------------------------------------ import
    async def import_tail(self, fqn: str, tail: dict[str, Any]) -> list[str]:
        """Fill empty gov_tags values from a tail. Existing values (any source) are never overwritten."""
        applied: list[str] = []
        contacts = await self.tags.get_contacts(fqn)
        existing = {t["key"] for t in await self.tags.get_tags(fqn)}
        for k, v in tail.items():
            if not is_managed_key(k) or v in (None, ""):
                continue
            v = str(v)
            if k in CONTACT_FIELDS:
                if contacts.get(k) in (None, ""):
                    after = await self.tags.set_contacts(fqn, {k: v}, source="imported", actor=SOURCE)
                    if after.get(k) == v:
                        applied.append(k)
            else:
                tk = k if k == "sensitivity" else k[len(TAG_PREFIX):]
                if tk in existing:
                    continue
                try:
                    if await self.tags.set_tag(fqn, tk, v, source="imported", actor=SOURCE):
                        applied.append(k)
                except ValueError:
                    log.info("skip import of %s=%r on %s: invalid", k, v, fqn)
        return applied

    # ------------------------------------------------------------ export
    async def desired_for(self, fqn: str) -> dict[str, str]:
        return desired_tail(await self.tags.get_tags(fqn), await self.tags.get_contacts(fqn))

    async def export_fqn(
        self, fqn: str, *, removed: set[str] | frozenset[str] = frozenset(), dry_run: bool = False,
        check_enabled: bool = True,
    ) -> dict[str, Any]:
        """Write the tail for one object. `removed` = tail keys to drop when no longer in gov_tags."""
        res: dict[str, Any] = {"fqn": fqn, "action": "noop"}
        try:
            split_target(fqn)
        except ValueError as e:
            return {**res, "action": "skipped", "reason": str(e)}
        if check_enabled and not enabled_for(fqn, await self.settings_map()):
            return {**res, "action": "skipped", "reason": "disabled"}
        kind, current = await self.read_comment(fqn)
        if kind is None:
            return {**res, "action": "skipped", "reason": "not_found"}
        desired = await self.desired_for(fqn)
        drop = [k for k in removed if k not in desired and is_managed_key(k)]
        new = comments.merge_tail(current, desired, drop)
        if new == (current or ""):
            return res
        res["comment"] = new
        if dry_run:
            return {**res, "action": "would_update"}
        cat, sch, tbl, col = split_target(fqn)
        rel = ".".join(quote_ident(p) for p in (cat, sch, tbl))
        lit = sql_literal(new) if new else "NULL"
        if col is None:
            sql = f"COMMENT ON {'VIEW' if kind == 'view' else 'TABLE'} {rel} IS {lit}"
        else:
            sql = f"COMMENT ON COLUMN {rel}.{quote_ident(col)} IS {lit}"
        try:
            await self.ctx.trino.execute_checked(sql, source=SOURCE)
        except Exception as e:
            log.warning("COMMENT failed for %s: %s", fqn, e)
            return {**res, "action": "error", "reason": str(e)}
        return {**res, "action": "updated"}

    # ------------------------------------------------------------ sync / drift
    async def sync(self, prefix: str | None = None, dry_run: bool = False) -> dict[str, Any]:
        rows = await self.settings_map()
        known = await self.known_fqns()
        cats = await self.scope_catalogs(rows, known)
        tails = await self.scan_tails(cats)

        def in_scope(f: str) -> bool:
            return enabled_for(f, rows) and (not prefix or f == prefix or f.startswith(prefix + "."))

        imported: dict[str, list[str]] = {}
        for f, tail in sorted(tails.items()):
            if in_scope(f) and not dry_run:
                got = await self.import_tail(f, tail)
                if got:
                    imported[f] = got
        targets = sorted({f for f in set(known) | set(tails) if in_scope(f)})
        results = [await self.export_fqn(f, dry_run=dry_run, check_enabled=False) for f in targets]
        counts: dict[str, int] = {}
        for r in results:
            counts[r["action"]] = counts.get(r["action"], 0) + 1
        return {"dry_run": dry_run, "imported": imported, "results": results, "counts": counts}

    async def drift(self) -> list[dict[str, Any]]:
        rows = await self.settings_map()
        known = await self.known_fqns()
        tails = await self.scan_tails(await self.scope_catalogs(rows, known))
        items: list[dict[str, Any]] = []
        for f in sorted(set(known) | set(tails)):
            if not enabled_for(f, rows):
                continue
            tail = {k: v for k, v in tails.get(f, {}).items() if is_managed_key(k)}
            want = await self.desired_for(f)
            diffs = [{"key": k, "comment": tail.get(k), "console": want.get(k)}
                     for k in sorted(set(tail) | set(want)) if tail.get(k) != want.get(k)]
            if diffs:
                items.append({"fqn": f, "differences": diffs})
        return items
