"""gov_ai_fill service: heuristics, LLM prompt/validation and suggestion queueing (never writes tags)."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from starkey_api.core.sqlsafe import quote_ident, split_fqn

log = logging.getLogger("starkey.gov_ai_fill")

SOURCE = "starkey-gov_ai_fill"
SENSITIVITIES = ("pii", "restricted", "internal", "public")
HEURISTIC_CONFIDENCE = 0.6
SAMPLE_ROWS = 5
RETRY_HOURS = 24

# Column-name heuristics -> pii.
PII_RE = re.compile(
    r"(e[-_]?mail|ssn|social[-_]?sec|phone|mobile|dob|birth|card[-_]?(no|num|number)?$|credit[-_]?card|"
    r"iban|address|(^|_)ip($|_)|ip[-_]?addr)",
    re.IGNORECASE,
)


class AiFillError(Exception):
    pass


class NotFound(AiFillError):
    pass


class LlmOutput(BaseModel):
    description: str | None = Field(default=None, max_length=1000)
    domain: str | None = Field(default=None, max_length=64)
    sensitivity: str | None = None
    column_sensitivity: dict[str, str] = Field(default_factory=dict)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)

    @field_validator("sensitivity")
    @classmethod
    def _sens(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        v = v.strip().lower()
        if v not in SENSITIVITIES:
            raise ValueError(f"invalid sensitivity {v!r}")
        return v

    @field_validator("column_sensitivity")
    @classmethod
    def _col_sens(cls, v: dict[str, str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for k, s in v.items():
            s = str(s).strip().lower()
            if s not in SENSITIVITIES:
                raise ValueError(f"invalid sensitivity {s!r} for column {k!r}")
            out[str(k).lower()] = s
        return out

    @field_validator("domain")
    @classmethod
    def _domain(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = re.sub(r"[^a-z0-9_-]+", "-", v.strip().lower()).strip("-")
        return v or None


def heuristic_columns(columns: list[str]) -> list[str]:
    """Column names (as given) whose names look like PII."""
    return [c for c in columns if PII_RE.search(c)]


def parse_llm_json(text: str) -> LlmOutput:
    """Strict JSON (an optional ``` fence is tolerated) validated with pydantic. Raises ValueError."""
    t = (text or "").strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", t, re.DOTALL)
    if m:
        t = m.group(1)
    try:
        data = json.loads(t)
    except json.JSONDecodeError as e:
        raise ValueError(f"not JSON: {e}") from e
    if not isinstance(data, dict):
        raise ValueError("JSON is not an object")
    try:
        return LlmOutput.model_validate(data)
    except ValidationError as e:
        raise ValueError(str(e)) from e


SYSTEM_PROMPT = (
    "You are a data governance assistant. Given a table's metadata, reply with ONE JSON object and nothing else: "
    '{"description": string, "domain": string, "sensitivity": "pii|restricted|internal|public", '
    '"column_sensitivity": {column_name: "pii|restricted|internal|public"}, "confidence": number 0..1}. '
    "Only include column_sensitivity entries for columns that are not public. Do not invent columns."
)


def build_prompt(
    fqn: str,
    columns: list[dict[str, Any]],
    comment: str | None,
    neighbours: list[dict[str, Any]],
    samples: list[list[Any]] | None,
) -> str:
    catalog, schema, table = fqn.split(".")[:3]
    lines = [f"catalog: {catalog}", f"schema: {schema}", f"table: {table}"]
    if comment:
        lines.append(f"existing comment: {comment}")
    lines.append("columns:")
    for c in columns:
        extra = f" -- {c['trino_comment']}" if c.get("trino_comment") else ""
        lines.append(f"  - {c['column_name']} {c.get('data_type') or ''}{extra}")
    if neighbours:
        lines.append("tags on neighbouring tables:")
        for n in neighbours:
            lines.append(f"  - {n['fqn']}: {n['key']}={n['value']}")
    if samples:
        lines.append(f"sample rows (up to {SAMPLE_ROWS}, column order as above):")
        for r in samples[:SAMPLE_ROWS]:
            lines.append("  " + json.dumps(r, default=str))
    return "\n".join(lines)


class AiFillService:
    def __init__(self, ctx: Any):
        self.ctx = ctx

    @property
    def db(self) -> Any:
        return self.ctx.db

    # -------------------------------------------------------------- settings
    async def get_settings(self) -> dict[str, Any]:
        row = await self.db.fetchrow("SELECT sampling, max_tables_per_run FROM gov_ai_fill_settings WHERE id = 1")
        if not row:
            return {"sampling": False, "max_tables_per_run": 20}
        return {"sampling": bool(row["sampling"]), "max_tables_per_run": int(row["max_tables_per_run"])}

    async def put_settings(self, sampling: bool | None, max_tables_per_run: int | None) -> dict[str, Any]:
        cur = await self.get_settings()
        if sampling is not None:
            cur["sampling"] = sampling
        if max_tables_per_run is not None:
            cur["max_tables_per_run"] = max_tables_per_run
        await self.db.execute(
            "INSERT INTO gov_ai_fill_settings (id, sampling, max_tables_per_run) VALUES (1, %s, %s) "
            "ON CONFLICT (id) DO UPDATE SET sampling = EXCLUDED.sampling, "
            "max_tables_per_run = EXCLUDED.max_tables_per_run",
            cur["sampling"],
            cur["max_tables_per_run"],
        )
        return cur

    # -------------------------------------------------------------- status
    async def status(self) -> dict[str, Any]:
        llm = self.ctx.registry.service("llm")
        llm_status: dict[str, Any] | None = None
        if llm is not None:
            try:
                llm_status = await llm.status()
            except Exception as e:  # noqa: BLE001
                llm_status = {"configured": False, "message": str(e)}
        runs = await self.db.fetch(
            "SELECT id, fqn, provider, ok, error, tokens, ts FROM gov_ai_fill_runs ORDER BY ts DESC, id DESC LIMIT 50"
        )
        return {
            "llm_available": bool(llm_status and llm_status.get("configured")),
            "llm": llm_status,
            "settings": await self.get_settings(),
            "items": runs,
            "total": len(runs),
        }

    # -------------------------------------------------------------- generate
    async def _tags(self) -> Any:
        tags = self.ctx.registry.service("gov_tags")
        if tags is None:
            raise AiFillError("gov_tags service is not available")
        return tags

    async def _sample(self, fqn: str) -> list[list[Any]] | None:
        sql = f"SELECT * FROM {'.'.join(quote_ident(p) for p in fqn.split('.'))} LIMIT {SAMPLE_ROWS}"
        try:
            res = await self.ctx.trino.execute(sql, user=self.ctx.settings.trino_user, source=SOURCE)
        except Exception:  # noqa: BLE001
            log.warning("gov_ai_fill sample failed for %s", fqn)
            return None
        if res.error is not None:
            log.warning("gov_ai_fill sample failed for %s: %s", fqn, res.error.message)
            return None
        return [list(r) for r in res.rows]

    async def _log_run(self, fqn: str, provider: str, ok: bool, error: str | None, tokens: int) -> None:
        await self.db.execute(
            "INSERT INTO gov_ai_fill_runs (fqn, provider, ok, error, tokens) VALUES (%s,%s,%s,%s,%s)",
            fqn,
            provider,
            ok,
            error,
            tokens,
        )

    async def generate(self, fqn: str, user: str | None = None) -> dict[str, Any]:
        """Queue suggestions for one table. Returns {fqn, provider, ok, error, suggestions: [...]}."""
        tags = await self._tags()
        try:
            parts = split_fqn(fqn.strip())
        except ValueError as e:
            raise NotFound(str(e)) from e
        fqn = ".".join(parts)
        if len(parts) != 3:
            raise NotFound(f"{fqn!r} is not a table fqn (catalog.schema.table)")
        table = await self.db.fetchrow(
            "SELECT fqn, trino_comment FROM gov_inventory_objects WHERE fqn = %s AND level IN ('table','view') "
            "AND NOT dropped",
            fqn,
        )
        if not table:
            raise NotFound(f"table {fqn} not found in the inventory")
        columns = await self.db.fetch(
            "SELECT column_name, data_type, trino_comment FROM gov_inventory_objects "
            "WHERE level = 'column' AND catalog = %s AND schema_name = %s AND table_name = %s AND NOT dropped "
            "ORDER BY fqn",
            *fqn.split("."),
        )
        existing = await tags.effective_tags(fqn)
        added: list[dict[str, Any]] = []

        async def suggest(target: str, field: str, value: str, conf: float, why: str) -> None:
            sid = await tags.add_suggestion(target, field, value, "ai", conf, why)
            if sid is not None:
                added.append({"id": sid, "fqn": target, "field": field, "value": value, "confidence": conf})

        # 1. heuristics (no LLM)
        for col in heuristic_columns([c["column_name"] for c in columns]):
            cfqn = f"{fqn}.{col.lower()}"
            if any(t["key"] == "sensitivity" for t in await tags.get_tags(cfqn)):
                continue
            await suggest(cfqn, "sensitivity", "pii", HEURISTIC_CONFIDENCE, f"column name {col!r} looks like PII")

        # 2. LLM
        provider, error, tokens = "heuristics", None, 0
        llm = self.ctx.registry.service("llm")
        need_desc = not (table.get("trino_comment") or "").strip()
        need_sens = "sensitivity" not in existing
        need_domain = "domain" not in existing
        if llm is not None and (need_desc or need_sens or need_domain):
            try:
                st = await llm.status()
            except Exception:  # noqa: BLE001
                st = {"configured": False}
            if st.get("configured"):
                provider = str(st.get("provider") or "llm")
                settings = await self.get_settings()
                samples = await self._sample(fqn) if settings["sampling"] and need_sens else None
                neighbours = await self.db.fetch(
                    "SELECT fqn, key, value FROM gov_tags_tags WHERE level = 'table' AND fqn LIKE %s AND fqn <> %s "
                    "ORDER BY fqn LIMIT 20",
                    fqn.rsplit(".", 1)[0] + ".%",
                    fqn,
                )
                prompt = build_prompt(fqn, columns, table.get("trino_comment"), neighbours, samples)
                try:
                    res = await llm.complete(
                        system=SYSTEM_PROMPT,
                        messages=[{"role": "user", "content": prompt}],
                        max_tokens=800,
                        json_mode=True,
                        user=user,
                    )
                    tokens = int(res.get("input_tokens", 0)) + int(res.get("output_tokens", 0))
                    out = parse_llm_json(res.get("text", ""))
                except ValueError as e:
                    error = f"invalid LLM output: {e}"
                    log.warning("gov_ai_fill discarded LLM output for %s: %s", fqn, e)
                except Exception as e:  # noqa: BLE001  (LLMUnavailable, RateLimited, transport)
                    error = f"LLM call failed: {e}"
                    log.warning("gov_ai_fill LLM call failed for %s: %s", fqn, e)
                else:
                    why = f"AI suggestion ({provider})"
                    if need_desc and out.description:
                        await suggest(fqn, "description", out.description, out.confidence, why)
                    if need_domain and out.domain:
                        await suggest(fqn, "domain", out.domain, out.confidence, why)
                    if need_sens and out.sensitivity:
                        await suggest(fqn, "sensitivity", out.sensitivity, out.confidence, why)
                    known = {c["column_name"].lower() for c in columns}
                    for col, sens in out.column_sensitivity.items():
                        if col not in known:
                            continue
                        cfqn = f"{fqn}.{col}"
                        if any(t["key"] == "sensitivity" for t in await tags.get_tags(cfqn)):
                            continue
                        await suggest(cfqn, "sensitivity", sens, out.confidence, why)
        await self._log_run(fqn, provider, error is None, error, tokens)
        return {"fqn": fqn, "provider": provider, "ok": error is None, "error": error, "suggestions": added}

    # -------------------------------------------------------------- batch
    async def candidates(self, limit: int) -> list[str]:
        """Untagged tables lacking a description or sensitivity, not attempted in the last 24h."""
        rows = await self.db.fetch(
            "SELECT u.fqn FROM gov_inventory_untagged u WHERE u.level = 'table' AND NOT u.dropped "
            "AND NOT EXISTS (SELECT 1 FROM gov_ai_fill_runs r WHERE r.fqn = u.fqn "
            "AND r.ts > now() - make_interval(hours => %s)) ORDER BY u.fqn LIMIT %s",
            RETRY_HOURS,
            limit,
        )
        return [r["fqn"] for r in rows]

    async def run_batch(self) -> dict[str, Any]:
        limit = (await self.get_settings())["max_tables_per_run"]
        done = failed = suggestions = 0
        for fqn in await self.candidates(limit):
            try:
                r = await self.generate(fqn)
                done += 1
                suggestions += len(r["suggestions"])
            except Exception:  # noqa: BLE001
                failed += 1
                log.exception("gov_ai_fill failed for %s", fqn)
        return {"tables": done, "failed": failed, "suggestions": suggestions}
