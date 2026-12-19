"""gov_tags service: tags, contacts with inheritance, history, suggestion queue."""

from __future__ import annotations

from collections import Counter
from typing import Any

from console_api.core.sqlsafe import split_fqn

from .contract import CONTACT_FIELDS

TAG_SOURCES = ("manual", "inferred", "ai", "imported", "propagated")
SUGGESTION_SOURCES = ("inferred", "ai", "derived-review")
SENSITIVITIES = ("pii", "restricted", "internal", "public")
LEVELS = {1: "catalog", 2: "schema", 3: "table", 4: "column"}
RESEND_DAYS = 30
CONTACT_PREFIX = "contact."


def _consensus(values: list[str], majority: float = 0.5, minimum: int = 1) -> str | None:
    """Most common value when it has at least `minimum` votes and more than `majority` of them."""
    if len(values) < minimum:
        return None
    top, n = Counter(values).most_common(1)[0]
    return top if n > len(values) * majority else None


class InvalidFqn(ValueError):
    pass


def canonical_fqn(raw: str) -> str:
    """Normalise to lowercase unquoted dot-joined form; raise InvalidFqn for anything that is not 1-4 parts."""
    try:
        parts = split_fqn((raw or "").strip())
    except ValueError as e:
        raise InvalidFqn(str(e)) from e
    if any(not p or any(c.isspace() for c in p) for p in parts):
        raise InvalidFqn(f"invalid fqn: {raw!r}")
    return ".".join(parts)


def level_of(fqn: str) -> str:
    return LEVELS[len(split_fqn(fqn))]


def ancestors(fqn: str) -> list[str]:
    """[fqn, parent, ..., catalog] (most specific first)."""
    parts = list(split_fqn(fqn))
    return [".".join(parts[:i]) for i in range(len(parts), 0, -1)]


def resolve_effective(
    fqn: str, contacts: dict[str, dict[str, Any]], defaults: dict[str, Any] | None = None
) -> dict[str, dict[str, Any]]:
    """Pure inheritance: per field, the closest ancestor with a non-empty value, else the settings default."""
    out: dict[str, dict[str, Any]] = {}
    chain = ancestors(fqn)
    for f in CONTACT_FIELDS:
        for a in chain:
            v = (contacts.get(a) or {}).get(f)
            if v not in (None, ""):
                out[f] = {"value": v, "inherited_from": a}
                break
        else:
            d = (defaults or {}).get(f)
            if d not in (None, ""):
                out[f] = {"value": d, "inherited_from": "settings"}
    return out


class GovTagsService:
    def __init__(self, ctx: Any):
        self.ctx = ctx

    @property
    def db(self) -> Any:
        return self.ctx.db

    # ---------------------------------------------------------------- helpers
    def _defaults(self) -> dict[str, Any]:
        s = self.ctx.settings
        return {f: getattr(s, f"default_{f}", None) for f in CONTACT_FIELDS}

    async def _history(self, fqn: str, key: str, old: Any, new: Any, actor: str | None, source: str) -> None:
        await self.db.execute(
            "INSERT INTO gov_tags_history (fqn, key, old_value, new_value, actor, source) VALUES (%s,%s,%s,%s,%s,%s)",
            fqn,
            key,
            old,
            new,
            actor,
            source,
        )

    def _publish(self, fqn: str, key: str) -> None:
        self.ctx.bus.publish("tag.changed", {"fqn": fqn, "key": key})

    # ---------------------------------------------------------------- tags
    async def get_tags(self, fqn: str) -> list[dict[str, Any]]:
        fqn = canonical_fqn(fqn)
        return await self.db.fetch(
            "SELECT id, fqn, level, key, value, source, confidence, created_by, updated_at "
            "FROM gov_tags_tags WHERE fqn = %s ORDER BY key",
            fqn,
        )

    async def list_tags(
        self, key: str | None = None, value: str | None = None, limit: int = 1000
    ) -> list[dict[str, Any]]:
        return await self.db.fetch(
            "SELECT id, fqn, level, key, value, source, confidence, created_by, updated_at FROM gov_tags_tags "
            "WHERE (%s::text IS NULL OR key = %s) AND (%s::text IS NULL OR value = %s) ORDER BY fqn, key LIMIT %s",
            key,
            key,
            value,
            value,
            limit,
        )

    async def set_tag(
        self,
        fqn: str,
        key: str,
        value: str,
        source: str = "manual",
        actor: str | None = None,
        confidence: float | None = None,
    ) -> bool:
        """Upsert. A manual tag is never overwritten by a non-manual source (returns False when skipped)."""
        fqn = canonical_fqn(fqn)
        key = (key or "").strip()
        value = "" if value is None else str(value)
        if not key:
            raise ValueError("tag key is required")
        if source not in TAG_SOURCES:
            raise ValueError(f"invalid source {source!r}")
        if key == "sensitivity" and value not in SENSITIVITIES:
            raise ValueError(f"sensitivity must be one of {', '.join(SENSITIVITIES)}")
        existing = await self.db.fetchrow(
            "SELECT value, source FROM gov_tags_tags WHERE fqn = %s AND key = %s", fqn, key
        )
        if existing and existing["source"] == "manual" and source != "manual":
            return False
        if existing and existing["value"] == value and existing["source"] == source:
            return True
        await self.db.execute(
            "INSERT INTO gov_tags_tags (fqn, level, key, value, source, confidence, created_by, updated_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s, now()) "
            "ON CONFLICT (fqn, key) DO UPDATE SET value = EXCLUDED.value, source = EXCLUDED.source, "
            "confidence = EXCLUDED.confidence, created_by = EXCLUDED.created_by, updated_at = now()",
            fqn,
            level_of(fqn),
            key,
            value,
            source,
            confidence,
            actor,
        )
        if not existing or existing["value"] != value:
            await self._history(fqn, key, existing["value"] if existing else None, value, actor, source)
            self._publish(fqn, key)
        return True

    async def delete_tag(self, fqn: str, key: str, actor: str | None = None) -> bool:
        fqn = canonical_fqn(fqn)
        existing = await self.db.fetchrow("SELECT value FROM gov_tags_tags WHERE fqn = %s AND key = %s", fqn, key)
        if not existing:
            return False
        await self.db.execute("DELETE FROM gov_tags_tags WHERE fqn = %s AND key = %s", fqn, key)
        await self._history(fqn, key, existing["value"], None, actor, "manual")
        self._publish(fqn, key)
        return True

    # ---------------------------------------------------------------- contacts
    async def get_contacts(self, fqn: str) -> dict[str, Any]:
        fqn = canonical_fqn(fqn)
        row = await self.db.fetchrow(
            "SELECT fqn, owner, team, oncall, support_channel, source, updated_at "
            "FROM gov_tags_contacts WHERE fqn = %s",
            fqn,
        )
        return row or {"fqn": fqn, "owner": None, "team": None, "oncall": None, "support_channel": None, "source": None}

    async def set_contacts(
        self, fqn: str, fields: dict[str, Any], source: str = "manual", actor: str | None = None
    ) -> dict[str, Any]:
        """Set the given contact fields (None clears). Non-manual sources only fill fields that are empty or
        not manually set (a row whose source is manual is never overwritten by non-manual writes)."""
        fqn = canonical_fqn(fqn)
        bad = set(fields) - set(CONTACT_FIELDS)
        if bad:
            raise ValueError(f"unknown contact fields: {sorted(bad)}")
        cur = await self.get_contacts(fqn)
        manual_row = cur.get("source") == "manual"
        changes: dict[str, Any] = {}
        for f, v in fields.items():
            v = None if v in ("", None) else str(v)
            if v == cur.get(f):
                continue
            if source != "manual" and manual_row and cur.get(f) not in (None, ""):
                continue
            changes[f] = v
        if changes:
            merged = {f: changes.get(f, cur.get(f)) for f in CONTACT_FIELDS}
            row_source = "manual" if (source == "manual" or manual_row) else source
            await self.db.execute(
                "INSERT INTO gov_tags_contacts (fqn, owner, team, oncall, support_channel, source, updated_at) "
                "VALUES (%s,%s,%s,%s,%s,%s, now()) ON CONFLICT (fqn) DO UPDATE SET owner = EXCLUDED.owner, "
                "team = EXCLUDED.team, oncall = EXCLUDED.oncall, support_channel = EXCLUDED.support_channel, "
                "source = EXCLUDED.source, updated_at = now()",
                fqn,
                merged["owner"],
                merged["team"],
                merged["oncall"],
                merged["support_channel"],
                row_source,
            )
            for f, v in changes.items():
                await self._history(fqn, CONTACT_PREFIX + f, cur.get(f), v, actor, source)
                self._publish(fqn, CONTACT_PREFIX + f)
        return await self.get_contacts(fqn)

    async def effective_contacts(self, fqn: str) -> dict[str, dict[str, Any]]:
        fqn = canonical_fqn(fqn)
        rows = await self.db.fetch(
            "SELECT fqn, owner, team, oncall, support_channel FROM gov_tags_contacts WHERE fqn = ANY(%s)",
            ancestors(fqn),
        )
        return resolve_effective(fqn, {r["fqn"]: r for r in rows}, self._defaults())

    async def effective_tags(self, fqn: str) -> dict[str, dict[str, Any]]:
        """Tags with inheritance (closest ancestor wins per key); each entry has value, source, inherited_from."""
        fqn = canonical_fqn(fqn)
        rows = await self.db.fetch(
            "SELECT fqn, key, value, source FROM gov_tags_tags WHERE fqn = ANY(%s)", ancestors(fqn)
        )
        depth = {a: i for i, a in enumerate(ancestors(fqn))}
        out: dict[str, dict[str, Any]] = {}
        for r in sorted(rows, key=lambda r: -depth[r["fqn"]]):  # catalog first, most specific last wins
            out[r["key"]] = {"value": r["value"], "source": r["source"], "inherited_from": r["fqn"]}
        return out

    async def count_team_refs(self, team: str) -> int:
        n = await self.db.fetchval("SELECT count(*) FROM gov_tags_contacts WHERE team = %s", team)
        return int(n or 0)

    # ---------------------------------------------------------------- history
    async def history(self, fqn: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        if fqn:
            return await self.db.fetch(
                "SELECT id, fqn, key, old_value, new_value, actor, source, ts FROM gov_tags_history "
                "WHERE fqn = %s ORDER BY ts DESC, id DESC LIMIT %s",
                canonical_fqn(fqn),
                limit,
            )
        return await self.db.fetch(
            "SELECT id, fqn, key, old_value, new_value, actor, source, ts FROM gov_tags_history "
            "ORDER BY ts DESC, id DESC LIMIT %s",
            limit,
        )

    # ---------------------------------------------------------------- suggestions
    async def add_suggestion(
        self,
        fqn: str,
        field: str,
        value: str,
        source: str,
        confidence: float | None = None,
        rationale: str | None = None,
    ) -> int | None:
        """Queue a suggestion. None when an identical one is pending or was rejected within the last 30 days."""
        fqn = canonical_fqn(fqn)
        if source not in SUGGESTION_SOURCES:
            raise ValueError(f"invalid suggestion source {source!r}")
        value = str(value)
        dup = await self.db.fetchval(
            "SELECT id FROM gov_tags_suggestions WHERE fqn = %s AND field = %s AND value = %s AND "
            "(status = 'pending' OR (status = 'rejected' AND decided_at > now() - make_interval(days => %s))) LIMIT 1",
            fqn,
            field,
            value,
            RESEND_DAYS,
        )
        if dup is not None:
            return None
        return await self.db.fetchval(
            "INSERT INTO gov_tags_suggestions (fqn, field, value, source, confidence, rationale) "
            "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
            fqn,
            field,
            value,
            source,
            confidence,
            rationale,
        )

    async def list_suggestions(
        self,
        status: str | None = None,
        limit: int = 500,
        schema: str | None = None,
        field: str | None = None,
        source: str | None = None,
        min_confidence: float | None = None,
    ) -> list[dict[str, Any]]:
        """Suggestions, newest first. `schema` is a catalog.schema (or catalog) prefix; `min_confidence` is 0-1."""
        prefix = canonical_fqn(schema) + ".%" if schema else None
        return await self.db.fetch(
            "SELECT id, fqn, field, value, source, confidence, rationale, status, created_at, decided_by, decided_at "
            "FROM gov_tags_suggestions WHERE (%s::text IS NULL OR status = %s) "
            "AND (%s::text IS NULL OR fqn LIKE %s) AND (%s::text IS NULL OR field = %s) "
            "AND (%s::text IS NULL OR source = %s) AND (%s::float8 IS NULL OR confidence >= %s) "
            "ORDER BY created_at DESC, id DESC LIMIT %s",
            status,
            status,
            prefix,
            prefix,
            field,
            field,
            source,
            source,
            min_confidence,
            min_confidence,
            limit,
        )

    async def bulk_decide(self, ids: list[int], verb: str, actor: str) -> dict[str, Any]:
        fn = self.accept_suggestion if verb == "accept" else self.reject_suggestion
        done: list[int] = []
        missing: list[int] = []
        for sid in ids:
            res = await fn(sid, actor)
            (missing if res is None else done).append(sid)
        return {"verb": verb, "done": done, "missing": missing}

    async def derive_contact_suggestions(self, schema: str, limit: int = 200) -> dict[str, Any]:
        """Heuristics for team / oncall / support_channel on tables in `schema` that have no value for the field.

        1. Same owner: the owner's other tables in the schema agree on a value (strongest signal).
        2. Schema siblings: a clear majority of the schema's tables share a value.
        Queued as source='inferred' through add_suggestion (so pending/recently rejected values are skipped).
        """
        schema = canonical_fqn(schema)
        if len(schema.split(".")) != 2:
            raise ValueError("schema must be catalog.schema")
        rows = await self.db.fetch(
            "SELECT fqn, owner, team, oncall, support_channel FROM gov_tags_contacts WHERE fqn LIKE %s",
            schema + ".%",
        )
        tables = [r for r in rows if len(split_fqn(r["fqn"])) == 3]
        created = 0
        for f in ("team", "oncall", "support_channel"):
            for r in tables:
                if r.get(f):
                    continue
                cand = (
                    _consensus([t[f] for t in tables if t[f] and t["owner"] and t["owner"] == r.get("owner")])
                    if r.get("owner")
                    else None
                )
                why = f"Owner {r.get('owner')}'s other tables in {schema} use this {f}"
                conf = 0.8
                if cand is None:
                    cand = _consensus([t[f] for t in tables if t[f]], majority=0.6, minimum=2)
                    why = f"Most tables in {schema} use this {f}"
                    conf = 0.6
                if cand is None or created >= limit:
                    continue
                sid = await self.add_suggestion(
                    r["fqn"], CONTACT_PREFIX + f, cand, "inferred", confidence=conf, rationale=why
                )
                if sid is not None:
                    created += 1
        return {"schema": schema, "created": created}

    async def accept_suggestion(self, sid: int, actor: str) -> dict[str, Any] | None:
        s = await self.db.fetchrow("SELECT * FROM gov_tags_suggestions WHERE id = %s", sid)
        if not s:
            return None
        if s["status"] != "pending":
            return {**s, "applied": False}
        src = "propagated" if s["source"] == "derived-review" else s["source"]
        if s["field"].startswith(CONTACT_PREFIX):
            cf = s["field"][len(CONTACT_PREFIX) :]
            after = await self.set_contacts(s["fqn"], {cf: s["value"]}, source=src, actor=actor)
            applied = after.get(cf) == s["value"]
        else:
            applied = await self.set_tag(s["fqn"], s["field"], s["value"], src, actor, s.get("confidence"))
        await self.db.execute(
            "UPDATE gov_tags_suggestions SET status = 'accepted', decided_by = %s, decided_at = now() WHERE id = %s",
            actor,
            sid,
        )
        s = await self.db.fetchrow("SELECT * FROM gov_tags_suggestions WHERE id = %s", sid) or s
        return {**s, "applied": bool(applied)}

    async def reject_suggestion(self, sid: int, actor: str) -> dict[str, Any] | None:
        s = await self.db.fetchrow("SELECT * FROM gov_tags_suggestions WHERE id = %s", sid)
        if not s:
            return None
        if s["status"] == "pending":
            await self.db.execute(
                "UPDATE gov_tags_suggestions SET status = 'rejected', decided_by = %s, decided_at = now() "
                "WHERE id = %s",
                actor,
                sid,
            )
            s = await self.db.fetchrow("SELECT * FROM gov_tags_suggestions WHERE id = %s", sid) or s
        return s
