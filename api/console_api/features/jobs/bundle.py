"""Bundle provider 'jobs' (order 40): jobs/<name>.yaml, generated jobs skipped."""

from __future__ import annotations

import re
from typing import Any

import yaml

from ...core.bundles import ApplyResult, BundleFile, PlanItem
from . import service

TAIL_RE = re.compile(r"\s*\[console:\{.*\}\]\s*$", re.S)
FIELDS = ("description", "team", "owner", "enabled", "retries", "retry_backoff_s", "timeout_s", "catalog",
          "template_id", "labels")


def _clean(text: str | None) -> str | None:
    return TAIL_RE.sub("", text) if text else text


def _doc(job: dict[str, Any], ver: dict[str, Any]) -> dict[str, Any]:
    doc: dict[str, Any] = {"name": job["name"]}
    for f in FIELDS:
        v = job.get(f)
        if v not in (None, {}, ""):
            doc[f] = _clean(v) if f == "description" else v
    if job.get("schema_name"):
        doc["schema"] = job["schema_name"]
    doc["statements"] = [dict(s) for s in ver["statements"]]
    if ver.get("params"):
        doc["params"] = ver["params"]
    if ver.get("session"):
        doc["session"] = ver["session"]
    return doc


def dump(doc: dict[str, Any]) -> bytes:
    return yaml.safe_dump(doc, sort_keys=True, default_flow_style=False, allow_unicode=True).encode("utf-8")


class JobsBundleProvider:
    id = "jobs"
    order = 40

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        names = None
        if isinstance(selection, dict) and isinstance(selection.get("jobs"), list):
            names = set(selection["jobs"])
        rows = await ctx.db.fetch("SELECT * FROM jobs_jobs WHERE NOT generated ORDER BY name")
        files = []
        for job in rows:
            if names is not None and job["name"] not in names:
                continue
            ver = await service.get_version(ctx.db, job["id"], job["current_version"])
            if ver:
                files.append(BundleFile(f"jobs/{job['name']}.yaml", dump(_doc(job, ver))))
        return files

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        items: list[PlanItem] = []
        for path in sorted(files):
            if not (path.startswith("jobs/") and path.endswith(".yaml")):
                continue
            doc = yaml.safe_load(files[path]) or {}
            name = str(doc.get("name") or path[5:-5])
            doc["name"] = name
            job = await ctx.db.fetchrow("SELECT * FROM jobs_jobs WHERE name = %s", name)
            warnings: list[str] = []
            try:
                service.normalize_spec(doc)
            except service.JobError as e:
                items.append(PlanItem(f"jobs:{name}", "jobs", "job", name, "blocked", str(e), [str(e)], {}))
                continue
            if job is None:
                action, summary = "create", f"create job {name}"
            elif job["generated"]:
                action, summary = "conflict", f"{name} is a generated job"
                warnings.append("generated jobs cannot be overwritten")
            else:
                ver = await service.get_version(ctx.db, job["id"], job["current_version"])
                same = ver and yaml.safe_load(dump(_doc(job, ver))) == yaml.safe_load(dump(doc))
                action, summary = ("noop", "unchanged") if same else ("update", f"new version of {name}")
            items.append(PlanItem(f"jobs:{name}", "jobs", "job", name, action, summary, warnings, {"doc": doc}))
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        doc = dict(item.payload["doc"])
        try:
            if item.action == "create":
                await service.create_job(ctx, doc, created_by="bundle")
            elif item.action == "update":
                doc.pop("name", None)
                doc.setdefault("params", {})
                doc.setdefault("session", {})
                await service.update_job(ctx, item.name, doc, created_by="bundle")
            else:
                return ApplyResult("skipped", item.summary)
        except (service.JobError, service.Conflict, service.NotFound) as e:
            return ApplyResult("failed", str(e))
        return ApplyResult("ok", item.summary)
