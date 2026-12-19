"""Client-tool normalisation: 'Superset 2.1' / 'trino-python-client/0.330' / 'dbt-trino' -> a stable tool id."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

# (regex, tool id), first match wins; matched against lower-cased source, client_info and user_agent.
_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(p), t)
    for p, t in [
        (r"superset", "superset"),
        (r"tableau", "tableau"),
        (r"power ?bi|pbi", "powerbi"),
        (r"looker", "looker"),
        (r"metabase", "metabase"),
        (r"grafana", "grafana"),
        (r"redash", "redash"),
        (r"mode\b", "mode"),
        (r"dbt", "dbt"),
        (r"airflow", "airflow"),
        (r"dagster", "dagster"),
        (r"prefect", "prefect"),
        (r"jupyter|ipython|notebook", "jupyter"),
        (r"datagrip|jetbrains", "datagrip"),
        (r"dbeaver", "dbeaver"),
        (r"trino-cli|trino cli", "trino-cli"),
        (r"trino-python|python-client|pyhive|sqlalchemy", "python"),
        (r"trino-jdbc|jdbc|presto-jdbc", "jdbc"),
        (r"trino-go|go-client", "go"),
        (r"console|starkey", "console"),
    ]
]


def normalize_tool(source: str | None, client_info: str | None = None, user_agent: str | None = None) -> str:
    """Stable lower-case tool id; falls back to the version-stripped source, then the user agent product."""
    for raw in (source, client_info, user_agent):
        s = (raw or "").lower()
        if not s:
            continue
        for rx, tool in _RULES:
            if rx.search(s):
                return tool
    for raw in (source, user_agent):
        s = re.sub(r"[\s/_-]*v?\d[\w.]*$", "", (raw or "").strip().lower())
        s = re.sub(r"[^a-z0-9._-]+", "-", s.split("/")[0]).strip("-")
        if s:
            return s
    return "unknown"


def merge_tools(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fold rows of (source, client_info, user_agent, queries, users) into one row per normalised tool.
    `users` is summed across raw variants (an upper bound); callers needing exact users query per tool."""
    acc: dict[str, dict[str, Any]] = defaultdict(lambda: {"queries": 0, "users": 0, "sources": set()})
    for r in rows:
        t = normalize_tool(r.get("source"), r.get("client_info"), r.get("user_agent"))
        a = acc[t]
        a["queries"] += int(r.get("queries") or 0)
        a["users"] += int(r.get("users") or 0)
        if r.get("source"):
            a["sources"].add(r["source"])
    out = [
        {"tool": t, "queries": a["queries"], "users": a["users"], "sources": sorted(a["sources"])[:5]}
        for t, a in acc.items()
    ]
    out.sort(key=lambda x: (-x["queries"], x["tool"]))
    return out
