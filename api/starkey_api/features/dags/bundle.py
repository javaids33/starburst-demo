"""Bundle provider 'dags' (order 50): dags/<name>.yaml, nodes reference jobs BY NAME, generated DAGs skipped."""

from __future__ import annotations

import inspect
from typing import Any

import yaml

from ...core.bundles import ApplyResult, BundleFile, PlanItem
from . import service
from .graph import DagError, normalize_graph


def dump(doc: dict[str, Any]) -> bytes:
    return yaml.safe_dump(doc, sort_keys=True, default_flow_style=False, allow_unicode=True).encode("utf-8")


async def _job_name(ctx: Any, job_id: Any) -> str | None:
    svc = ctx.registry.service("jobs")
    if svc is None:
        return None
    job = svc.get_job(job_id)
    if inspect.isawaitable(job):
        job = await job
    return job["name"] if job else None


async def _doc(ctx: Any, dag: dict[str, Any], ver: dict[str, Any]) -> dict[str, Any]:
    nodes = []
    for n in ver["nodes"]:
        item = {k: v for k, v in n.items() if k != "job_id" and v is not None}
        item["job_name"] = await _job_name(ctx, n["job_id"]) or str(n["job_id"])
        nodes.append(item)
    doc: dict[str, Any] = {"name": dag["name"], "max_parallel": dag["max_parallel"], "nodes": nodes,
                           "edges": [dict(e) for e in ver["edges"]]}
    for f in ("description", "team", "owner"):
        if dag.get(f):
            doc[f] = dag[f]
    return doc


class DagsBundleProvider:
    id = "dags"
    order = 50

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        names = None
        if isinstance(selection, dict) and isinstance(selection.get("dags"), list):
            names = set(selection["dags"])
        rows = await ctx.db.fetch("SELECT * FROM dags_dags WHERE NOT generated ORDER BY name")
        files = []
        for dag in rows:
            if names is not None and dag["name"] not in names:
                continue
            ver = await service.get_version(ctx.db, dag["id"], dag["current_version"])
            if ver:
                files.append(BundleFile(f"dags/{dag['name']}.yaml", dump(await _doc(ctx, dag, ver))))
        return files

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        items: list[PlanItem] = []
        for path in sorted(files):
            if not (path.startswith("dags/") and path.endswith(".yaml")):
                continue
            doc = yaml.safe_load(files[path]) or {}
            name = str(doc.get("name") or path[5:-5])
            doc["name"] = name
            dag = await ctx.db.fetchrow("SELECT * FROM dags_dags WHERE name = %s", name)
            try:
                normalize_graph(doc.get("nodes"), doc.get("edges"))
                missing = [str(n.get("job_name")) for n in doc["nodes"]
                           if await _job_name(ctx, n.get("job_name")) is None]
                if missing:
                    raise DagError(f"unknown job(s): {', '.join(sorted(set(missing)))}")
            except DagError as e:
                items.append(PlanItem(f"dags:{name}", "dags", "dag", name, "blocked", str(e), [str(e)], {}))
                continue
            warnings: list[str] = []
            if dag is None:
                action, summary = "create", f"create DAG {name}"
            elif dag["generated"]:
                action, summary = "conflict", f"{name} is a generated DAG"
                warnings.append("generated DAGs cannot be overwritten")
            else:
                ver = await service.get_version(ctx.db, dag["id"], dag["current_version"])
                same = ver and yaml.safe_load(dump(await _doc(ctx, dag, ver))) == yaml.safe_load(dump(doc))
                action, summary = ("noop", "unchanged") if same else ("update", f"new version of {name}")
            items.append(PlanItem(f"dags:{name}", "dags", "dag", name, action, summary, warnings, {"doc": doc}))
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        doc = dict(item.payload["doc"])
        try:
            if item.action == "create":
                await service.create_dag(ctx, doc, created_by="bundle")
            elif item.action == "update":
                dag = await service.get_dag(ctx.db, item.name)
                doc.pop("name", None)
                await service.update_dag(ctx, dag["id"], doc, created_by="bundle")
            else:
                return ApplyResult("skipped", item.summary)
        except (DagError, service.Conflict, service.NotFound) as e:
            return ApplyResult("failed", str(e))
        return ApplyResult("ok", item.summary)
