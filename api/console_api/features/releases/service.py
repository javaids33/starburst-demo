# ruff: noqa: E501
"""Release lifecycle: draft -> planned -> approved -> scheduled -> applying -> applied | failed | rolled_back."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from console_api.core import runs
from console_api.core.db import Jsonb

from . import applier, ddl, planner
from .live import LiveError

STATES = ("draft", "planned", "approved", "scheduled", "applying", "applied", "failed", "rolled_back")
EDITABLE = ("draft", "planned", "approved")
SOURCE_KINDS = ("ddl", "catalog_json", "diff")
LIST_COLUMNS = (
    "id, name, description, target_env, catalog, source_kind, state, risk, summary, window_start, schedule_id, "
    "apply_count, created_by, approved_by, approved_at, planned_at, applied_at, finished_at, error, created_at, updated_at"
)
ORPHAN_AFTER = timedelta(minutes=5)
SCHEDULE_GRACE_S = 90

_tasks: set[asyncio.Task[Any]] = set()


class ReleaseError(ValueError):
    """Invalid input (HTTP 422)."""


class NotFound(LookupError):
    pass


class StateError(RuntimeError):
    """The release is not in a state that allows the action (HTTP 409)."""


def utcnow() -> datetime:
    return datetime.now(UTC)


def cron_for(when: datetime) -> str:
    w = when.astimezone(UTC)
    return f"{w.minute} {w.hour} {w.day} {w.month} *"


def validate_source(kind: str, source: Any) -> dict[str, Any]:
    if kind not in SOURCE_KINDS:
        raise ReleaseError(f"source kind must be one of {list(SOURCE_KINDS)}")
    if not isinstance(source, dict):
        raise ReleaseError("source must be an object")
    if kind == "ddl" and not (source.get("statements") or source.get("text")):
        raise ReleaseError("a ddl source needs 'statements' (list) or 'text'")
    if kind == "catalog_json" and not isinstance(source.get("catalog"), dict):
        raise ReleaseError("a catalog_json source needs 'catalog' (the catalog JSON object)")
    if kind == "diff" and not (source.get("from") and source.get("to")):
        raise ReleaseError("a diff source needs 'from' and 'to' ('live', {version: id} or {catalog: {...}})")
    return source


class ReleaseService:
    """Registered as service 'releases'."""

    def __init__(self, ctx: Any):
        self.ctx = ctx

    @property
    def db(self) -> Any:
        return self.ctx.db

    # ------------------------------------------------------------------ reads
    async def row(self, rid: int) -> dict[str, Any]:
        r = await self.db.fetchrow("SELECT * FROM releases_releases WHERE id = %s", rid)
        if r is None:
            raise NotFound(f"release {rid} not found")
        return r

    async def list_releases(self, state: str | None = None, limit: int = 200, offset: int = 0) -> dict[str, Any]:
        where, args = "", []
        if state:
            if state not in STATES:
                raise ReleaseError(f"state must be one of {list(STATES)}")
            where, args = "WHERE state = %s", [state]
        rows = await self.db.fetch(
            f"SELECT {LIST_COLUMNS} FROM releases_releases {where} "
            "ORDER BY COALESCE(window_start, created_at) DESC, id DESC LIMIT %s OFFSET %s",
            *args, limit, offset,
        )
        counts = await self.db.fetch("SELECT state, count(*) AS n FROM releases_releases GROUP BY state")
        return {"items": rows, "total": sum(int(c["n"]) for c in counts), "counts": {c["state"]: int(c["n"]) for c in counts}}

    async def get(self, rid: int) -> dict[str, Any]:
        rel = await self.row(rid)
        rel["steps"] = await self.db.fetch("SELECT * FROM releases_steps WHERE release_id = %s ORDER BY idx", rid)
        rel["events"] = await self.db.fetch("SELECT * FROM releases_events WHERE release_id = %s ORDER BY id", rid)
        return rel

    async def upcoming(self, limit: int = 20) -> list[dict[str, Any]]:
        return await self.db.fetch(
            f"SELECT {LIST_COLUMNS} FROM releases_releases WHERE state = 'scheduled' ORDER BY window_start LIMIT %s", limit
        )

    # ------------------------------------------------------------------ events and notifications
    async def event(self, rid: int, actor: str | None, event: str, detail: str = "") -> None:
        await self.db.execute(
            "INSERT INTO releases_events (release_id, actor, event, detail) VALUES (%s,%s,%s,%s)",
            rid, actor, event, detail[:2000],
        )

    async def _touch(self, rid: int) -> None:
        await self.db.execute("UPDATE releases_releases SET updated_at = now() WHERE id = %s", rid)

    async def notify(self, rel: dict[str, Any], kind: str, title: str, body: str, severity: str = "info") -> None:
        svc = self.ctx.registry.service("notify")
        if svc is None:
            return
        people: list[str] = []
        for who in [*((rel.get("summary") or {}).get("owners") or []), rel.get("created_by"), rel.get("approved_by")]:
            if who and who not in people and who != "anonymous":
                people.append(str(who))
        try:
            await svc.send(
                kind=kind, title=title, body=body, severity=severity,
                link=f"/workflows/releases?id={rel['id']}", recipients=people or None,
                dedup_key=f"release:{rel['id']}:{kind}:{rel.get('apply_count', 0)}:{rel.get('window_start')}",
            )
            await self.event(rel["id"], "system", "notified", f"{kind}: {', '.join(people) or 'default channel'}")
        except Exception:
            self.ctx.log.exception("releases: notify failed for release %s", rel["id"])

    # ------------------------------------------------------------------ create / edit / delete
    async def create(self, user: str, data: dict[str, Any]) -> dict[str, Any]:
        name = (data.get("name") or "").strip()
        if not name:
            raise ReleaseError("name is required")
        kind = data.get("source_kind") or "ddl"
        source = validate_source(kind, data.get("source") or {})
        row = await self.db.fetchrow(
            "INSERT INTO releases_releases (name, description, target_env, catalog, source_kind, source, created_by) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            name, data.get("description") or "", data.get("target_env") or "prod",
            (data.get("catalog") or None), kind, Jsonb(source), user,
        )
        assert row is not None
        await self.event(row["id"], user, "created", f"{kind} source")
        return row

    async def create_planned(self, *, title: str, description: str = "", planned_for: Any = None,
                             items: list[dict[str, Any]] | None = None, created_by: str = "system") -> dict[str, Any]:
        """Contract used by dataset_heat.schedule_drop: a draft release of DROP statements (never applied here)."""
        stmts = [i["sql"] for i in (items or []) if i.get("sql")]
        mvs = [i["fqn"] for i in (items or []) if not i.get("sql")]
        desc = description or ""
        if planned_for:
            desc += f" Planned for {planned_for}."
        if mvs:
            desc += " Managed MVs to drop through managed_mv: " + ", ".join(mvs)
        if not stmts:
            raise ReleaseError("no SQL statements among the items")
        return await self.create(created_by, {"name": title, "description": desc.strip(), "source_kind": "ddl",
                                              "source": {"statements": stmts}})

    async def update(self, rid: int, user: str, data: dict[str, Any]) -> dict[str, Any]:
        rel = await self.row(rid)
        if rel["state"] not in EDITABLE:
            raise StateError(f"a {rel['state']} release cannot be edited")
        kind = data.get("source_kind") or rel["source_kind"]
        source = validate_source(kind, data["source"]) if data.get("source") is not None else rel["source"]
        if data.get("source") is None and kind != rel["source_kind"]:
            raise ReleaseError("changing the source kind needs a new source")
        async with self.db.transaction() as tx:
            await tx.execute("DELETE FROM releases_steps WHERE release_id = %s", rid)
            await tx.execute(
                "UPDATE releases_releases SET name = %s, description = %s, target_env = %s, catalog = %s, "
                "source_kind = %s, source = %s, state = 'draft', risk = NULL, summary = '{}'::jsonb, "
                "impact = '[]'::jsonb, approved_by = NULL, approved_at = NULL, updated_at = now() WHERE id = %s",
                (data.get("name") or rel["name"]).strip(),
                data.get("description") if data.get("description") is not None else rel["description"],
                data.get("target_env") or rel["target_env"],
                (data.get("catalog") or None) if "catalog" in data else rel["catalog"],
                kind, Jsonb(source), rid,
            )
        await self.event(rid, user, "edited", "back to draft; plan again")
        return await self.row(rid)

    async def delete(self, rid: int, user: str) -> None:
        rel = await self.row(rid)
        if rel["state"] in ("applying", "applied", "failed", "scheduled"):
            raise StateError(f"a {rel['state']} release cannot be deleted" + ("; unschedule it first" if rel["state"] == "scheduled" else ""))
        await self._schedules_call("delete_for_target", rid)
        await self.db.execute("DELETE FROM releases_releases WHERE id = %s", rid)

    # ------------------------------------------------------------------ plan
    async def plan(self, rid: int, user: str) -> dict[str, Any]:
        rel = await self.row(rid)
        if rel["state"] not in EDITABLE:
            raise StateError(f"a {rel['state']} release cannot be planned")
        try:
            plan = await planner.build_plan(self.ctx, rel, user)
        except (planner.PlanError, LiveError) as e:
            raise ReleaseError(str(e)) from e
        async with self.db.transaction() as tx:
            await tx.execute("DELETE FROM releases_steps WHERE release_id = %s", rid)
            for s in plan["steps"]:
                findings = [*s["findings"]]
                if s.get("reasons"):
                    findings.append({"severity": "info", "message": "risk: " + "; ".join(s["reasons"]), "source": "risk"})
                await tx.execute(
                    "INSERT INTO releases_steps (release_id, idx, kind, object_fqn, sql, risk, findings, before_text, after_text) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    rid, s["idx"], s["kind"], s["object_fqn"], s["sql"], s["risk"], Jsonb(findings),
                    s["before_text"], s["after_text"],
                )
            await tx.execute(
                "UPDATE releases_releases SET state = 'planned', risk = %s, summary = %s, impact = %s, planned_at = now(), "
                "approved_by = NULL, approved_at = NULL, error = NULL, updated_at = now() WHERE id = %s",
                plan["risk"], Jsonb(plan["summary"]), Jsonb(plan["impact"]), rid,
            )
        sm = plan["summary"]
        await self.event(
            rid, user, "planned",
            f"{sm['steps']} step(s), risk {plan['risk']}, {sm['errors']} error(s), {sm['warnings']} warning(s), "
            f"validator {sm['validator']}",
        )
        return await self.get(rid)

    # ------------------------------------------------------------------ state transitions
    async def _move(self, rid: int, to: str, frm: tuple[str, ...], sets: str = "", *args: Any) -> dict[str, Any]:
        extra = f", {sets}" if sets else ""
        row = await self.db.fetchrow(
            f"UPDATE releases_releases SET state = %s, updated_at = now(){extra} WHERE id = %s AND state = ANY(%s) RETURNING *",
            to, *args, rid, list(frm),
        )
        if row is None:
            cur = await self.row(rid)
            raise StateError(f"release {rid} is {cur['state']}; expected {' or '.join(frm)}")
        return row

    async def approve(self, rid: int, user: str) -> dict[str, Any]:
        rel = await self.row(rid)
        if rel["state"] == "planned" and int((rel["summary"] or {}).get("errors") or 0) > 0:
            raise StateError("the plan has validation errors; fix the statements and plan again")
        await self._move(rid, "approved", ("planned",), "approved_by = %s, approved_at = now()", user)
        await self.event(rid, user, "approved")
        return await self.get(rid)

    async def _schedules_call(self, method: str, rid: int, *args: Any, **kw: Any) -> Any:
        svc = self.ctx.registry.service("schedules")
        if svc is None:
            return None
        try:
            return await getattr(svc, method)("release", str(rid), *args, **kw)
        except Exception:
            self.ctx.log.exception("releases: schedules.%s failed for release %s", method, rid)
            return None

    async def schedule(self, rid: int, user: str, window_start: datetime) -> dict[str, Any]:
        if window_start.tzinfo is None:
            window_start = window_start.replace(tzinfo=UTC)
        window_start = window_start.astimezone(UTC).replace(second=0, microsecond=0)
        if window_start < utcnow() - timedelta(seconds=30):
            raise ReleaseError("the apply window must be in the future")
        rel = await self._move(rid, "scheduled", ("approved", "scheduled"), "window_start = %s", window_start)
        sched = await self._schedules_call(
            "upsert_for_target", rid, cron_for(window_start), name=f"release:{rid}:{rel['name'][:80]}", target_name=rel["name"],
            timezone="UTC", misfire_policy="run_once", max_concurrent=1, failure_limit=1, owner=rel["created_by"],
            enabled=True,
        )
        sid = str(sched["id"]) if sched else None
        await self.db.execute("UPDATE releases_releases SET schedule_id = %s WHERE id = %s", sid, rid)
        await self.event(rid, user, "scheduled", f"apply window {window_start.isoformat()}"
                         + (" (calendar entry created)" if sid else " (schedules not installed; the release worker applies it)"))
        rel = await self.row(rid)
        await self.notify(
            rel, "release.scheduled", f"Release '{rel['name']}' scheduled for {window_start:%Y-%m-%d %H:%M} UTC",
            self._body(rel, "will be applied at the scheduled time"), "info",
        )
        return await self.get(rid)

    async def unschedule(self, rid: int, user: str) -> dict[str, Any]:
        await self._move(rid, "approved", ("scheduled",), "window_start = NULL, schedule_id = NULL")
        await self._schedules_call("delete_for_target", rid)
        await self.event(rid, user, "unscheduled")
        return await self.get(rid)

    @staticmethod
    def _body(rel: dict[str, Any], what: str) -> str:
        sm = rel.get("summary") or {}
        return (f"{sm.get('steps', 0)} change(s) to {sm.get('objects', 0)} object(s) in {rel['target_env']} {what}. "
                f"Risk: {rel.get('risk') or 'unknown'}; {sm.get('downstream_total', 0)} downstream object(s) may be affected.")

    # ------------------------------------------------------------------ apply
    async def start_apply(self, rid: int, user: str | None, trigger: str = "manual", wait: bool = False) -> str:
        """Claim the release (-> applying) and run it. Returns the run id. Raises StateError if not claimable."""
        rel = await self._move(
            rid, "applying", ("approved", "scheduled", "failed"), "apply_count = apply_count + 1, error = NULL"
        )
        run_id = f"release-{rid}-{rel['apply_count']}"
        await self.event(rid, user or "system", "apply_started", f"{trigger} (attempt {rel['apply_count']})")
        coro = self._apply(rid, run_id, user, trigger)
        if wait:
            await coro
        else:
            task = asyncio.create_task(coro, name=run_id)
            _tasks.add(task)
            task.add_done_callback(_tasks.discard)
        return run_id

    async def _apply(self, rid: int, run_id: str, user: str | None, trigger: str) -> None:
        started = utcnow()
        error: str | None = None
        outputs: list[str] = []
        try:
            rel = await self.row(rid)
            who = user or rel.get("approved_by") or self.ctx.settings.trino_user
            steps = await self.db.fetch("SELECT * FROM releases_steps WHERE release_id = %s ORDER BY idx", rid)
            catalog = (rel["summary"] or {}).get("default_catalog") or rel.get("catalog")
            for s in steps:
                if s["status"] == "ok":
                    continue
                parsed = ddl.classify(s["sql"], catalog)
                try:
                    info = await applier.capture_rollback(self.ctx, parsed, who)
                except LiveError as e:
                    await self._step_failed(s["id"], f"could not record rollback info: {e}")
                    error = f"step {s['idx'] + 1}: could not record rollback info: {e}"
                    break
                await self.db.execute(
                    "UPDATE releases_steps SET status = 'running', started_at = now(), error = NULL, rollback_info = %s WHERE id = %s",
                    Jsonb(info), s["id"],
                )
                qid, err = await applier.run_statement(self.ctx, parsed.sql, who, rid)
                if err:
                    await self.db.execute(
                        "UPDATE releases_steps SET status = 'failed', error = %s, query_id = %s, finished_at = now() WHERE id = %s",
                        err[:2000], qid, s["id"],
                    )
                    error = f"step {s['idx'] + 1} failed: {err}"
                    break
                await self.db.execute(
                    "UPDATE releases_steps SET status = 'ok', query_id = %s, finished_at = now() WHERE id = %s", qid, s["id"]
                )
                if s["object_fqn"] and s["object_fqn"] not in outputs:
                    outputs.append(s["object_fqn"])
                await self._touch(rid)
            if error:
                await self.db.execute(
                    "UPDATE releases_steps SET status = 'skipped' WHERE release_id = %s AND status = 'pending'", rid
                )
        except Exception as e:  # never leave a release stuck in applying
            self.ctx.log.exception("releases: apply of release %s crashed", rid)
            error = f"internal error: {e}"
        finished = utcnow()
        final = "failed" if error else "applied"
        # The state flips last, so a client that sees 'applied' also sees the events, notifications and run.finished.
        await self.event(rid, user or "system", final, error or f"{len(outputs)} object(s) changed")
        rel = await self.row(rid)
        if final == "applied":
            await self._schedules_call("pause_for_target", rid)
        await self.notify(
            rel, f"release.{final}",
            f"Release '{rel['name']}' {'applied' if final == 'applied' else 'FAILED'}",
            self._body(rel, "was applied" if final == "applied" else f"failed: {error}"),
            "info" if final == "applied" else "warning",
        )
        await runs.finish(
            self.ctx, target_type="release", target_id=str(rid), target_name=rel["name"], run_id=run_id,
            state="succeeded" if final == "applied" else "failed", trigger=trigger, started_at=started,
            finished_at=finished, error=error, outputs=outputs,
        )
        await self.db.execute(
            "UPDATE releases_releases SET state = %s, error = %s, finished_at = %s, "
            "applied_at = CASE WHEN %s THEN %s ELSE applied_at END, updated_at = now() WHERE id = %s",
            final, error, finished, final == "applied", finished, rid,
        )

    async def _step_failed(self, step_id: int, msg: str) -> None:
        await self.db.execute(
            "UPDATE releases_steps SET status = 'failed', error = %s, finished_at = now() WHERE id = %s", msg[:2000], step_id
        )

    # ------------------------------------------------------------------ rollback
    async def start_rollback(self, rid: int, user: str, wait: bool = False) -> None:
        rel = await self.row(rid)
        prev = rel["state"]
        if prev not in ("applied", "failed"):
            raise StateError(f"release {rid} is {prev}; only an applied or failed release can be rolled back")
        n = await self.db.fetchval("SELECT count(*) FROM releases_steps WHERE release_id = %s AND status = 'ok'", rid)
        if not n:
            raise StateError("no step of this release was applied, so there is nothing to roll back")
        await self._move(rid, "applying", (prev,))
        await self.event(rid, user, "rollback_started", f"restoring {n} applied step(s)")
        coro = self._rollback(rid, user, prev)
        if wait:
            await coro
        else:
            task = asyncio.create_task(coro, name=f"release-{rid}-rollback")
            _tasks.add(task)
            task.add_done_callback(_tasks.discard)

    async def _rollback(self, rid: int, user: str, prev_state: str) -> None:
        error: str | None = None
        skipped = 0
        try:
            steps = await self.db.fetch(
                "SELECT * FROM releases_steps WHERE release_id = %s AND status = 'ok' ORDER BY idx DESC", rid
            )
            for s in steps:
                info = s["rollback_info"] or {}
                stmts: list[str] = list(info.get("rollback_sql") or [])
                if not stmts:
                    skipped += 1
                    await self.event(
                        rid, user, "rollback_skipped",
                        f"step {s['idx'] + 1} ({s['kind']}): " + (info.get("note") or "nothing to restore"),
                    )
                    await self.db.execute("UPDATE releases_steps SET status = 'rolled_back' WHERE id = %s", s["id"])
                    continue
                for sql in stmts:
                    _, err = await applier.run_statement(self.ctx, sql, user, rid)
                    if err:
                        await self.db.execute(
                            "UPDATE releases_steps SET status = 'rollback_failed', error = %s WHERE id = %s", err[:2000], s["id"]
                        )
                        error = f"rollback of step {s['idx'] + 1} failed: {err}"
                        break
                if error:
                    break
                await self.db.execute("UPDATE releases_steps SET status = 'rolled_back' WHERE id = %s", s["id"])
                await self._touch(rid)
        except Exception as e:
            self.ctx.log.exception("releases: rollback of release %s crashed", rid)
            error = f"internal error: {e}"
        if error:
            await self.db.execute(
                "UPDATE releases_releases SET state = %s, error = %s, updated_at = now() WHERE id = %s", prev_state, error, rid
            )
            await self.event(rid, user, "rollback_failed", error)
        else:
            await self.db.execute(
                "UPDATE releases_releases SET state = 'rolled_back', error = NULL, finished_at = now(), updated_at = now() "
                "WHERE id = %s", rid,
            )
            await self.event(rid, user, "rolled_back", f"{skipped} step(s) had nothing to restore" if skipped else "")
        rel = await self.row(rid)
        await self.notify(
            rel, "release.rolled_back" if not error else "release.rollback_failed",
            f"Release '{rel['name']}' {'rolled back' if not error else 'rollback FAILED'}",
            self._body(rel, "was rolled back" if not error else f"rollback failed: {error}"),
            "warning",
        )

    # ------------------------------------------------------------------ worker support
    async def due_for_worker(self) -> list[int]:
        grace = SCHEDULE_GRACE_S if self.ctx.registry.service("schedules") is not None else 0
        rows = await self.db.fetch(
            "SELECT id FROM releases_releases WHERE state = 'scheduled' AND window_start <= %s ORDER BY window_start",
            utcnow() - timedelta(seconds=grace),
        )
        return [int(r["id"]) for r in rows]

    async def fail_orphans(self) -> int:
        running = {t.get_name() for t in _tasks}
        rows = await self.db.fetch(
            "SELECT id, apply_count FROM releases_releases WHERE state = 'applying' AND updated_at < %s",
            utcnow() - ORPHAN_AFTER,
        )
        n = 0
        for r in rows:
            if f"release-{r['id']}-{r['apply_count']}" in running or f"release-{r['id']}-rollback" in running:
                continue
            await self.db.execute(
                "UPDATE releases_releases SET state = 'failed', error = 'interrupted: the API restarted while applying', "
                "updated_at = now() WHERE id = %s AND state = 'applying'", r["id"],
            )
            await self.db.execute(
                "UPDATE releases_steps SET status = 'failed', error = 'interrupted' WHERE release_id = %s AND status = 'running'",
                r["id"],
            )
            await self.event(r["id"], "system", "failed", "interrupted: the API restarted while applying")
            n += 1
        return n


async def schedule_target(ctx: Any, target_id: Any, params: dict[str, Any] | None, trigger: str) -> str:
    """Registry schedule_target 'release': apply the release when its window fires."""
    svc = ctx.registry.service("releases")
    if svc is None:
        raise LookupError("releases service not available")
    rid = int(target_id)
    try:
        rel = await svc.row(rid)
    except NotFound as e:
        raise LookupError(str(e)) from e
    if rel["state"] != "scheduled":
        raise LookupError(f"release {rid} is {rel['state']}, not scheduled")
    if trigger != "manual" and rel.get("window_start") and rel["window_start"] > utcnow() + timedelta(minutes=5):
        raise LookupError(f"release {rid} window {rel['window_start'].isoformat()} is not due")
    try:
        return await svc.start_apply(rid, None, trigger="schedule" if trigger == "cron" else trigger)
    except StateError as e:  # the worker claimed it first
        raise LookupError(str(e)) from e
