"""Reads a catalog_as_code version (a commit of the catalog git repo) as a Catalog. Optional dependency."""

from __future__ import annotations

import asyncio
import importlib
import json
from typing import Any

from .catalog import Catalog

CONCURRENCY = 8


class VersionsUnavailable(RuntimeError):
    pass


def _service_module() -> Any:
    try:
        return importlib.import_module("console_api.features.catalog_as_code.service")
    except ImportError as e:
        raise VersionsUnavailable(
            "catalog_as_code is not installed: upload the catalog JSON (source kind catalog_json) instead"
        ) from e


async def load_version(ctx: Any, ref: Any, catalog: str | None, schemas: list[str] | None = None) -> Catalog:
    """The catalog_as_code tree at `ref` (HEAD, sha or prefix) restricted to `catalog` (and `schemas`).

    table.json -> columns, view.json -> sql; managed MVs (mv.json) are not DDL objects and are skipped."""
    svc = _service_module()
    try:
        listing = await svc.files(str(ref))
    except LookupError as e:
        raise LookupError(f"catalog version {ref!r} not found") from e
    wanted = {s.lower() for s in schemas or []}
    items = [
        i for i in listing["items"]
        if i.get("kind") in ("table", "view") and i["name"].count(".") == 2
        and (catalog is None or i["name"].split(".")[0] == catalog.lower())
        and (not wanted or i["name"].split(".")[1] in wanted)
    ]
    cats = sorted({i["name"].split(".")[0] for i in items})
    if len(cats) > 1:
        raise ValueError(f"version {ref!r} covers catalogs {cats}; set the release's default catalog")
    cat = Catalog(cats[0] if cats else (catalog or "").lower() or "iceberg")
    sem = asyncio.Semaphore(CONCURRENCY)

    async def read(item: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        async with sem:
            text = await svc.file_content(str(ref), item["path"])
        return item, json.loads(text)

    for item, doc in await asyncio.gather(*(read(i) for i in items)):
        _, schema, name = item["name"].split(".")
        sch = cat.schema(schema)
        if item["kind"] == "table":
            sch.tables[name] = [(str(c["name"]).lower(), str(c["type"]).lower()) for c in doc.get("columns") or []]
        elif doc.get("sql"):
            sch.views[name] = str(doc["sql"]).strip()
    return cat
