# ruff: noqa: E501
"""Client tool and driver normalisation from query_events.source and user_agent (pure)."""

from __future__ import annotations

import re

KNOWN_TOOLS = {
    "tableau": "tableau", "superset": "superset", "metabase": "metabase", "jupyter": "jupyter", "dbeaver": "dbeaver",
    "dbt": "dbt", "airflow": "airflow", "dagster": "dagster", "spark": "spark", "powerbi": "power-bi",
    "power bi": "power-bi", "looker": "looker", "grafana": "grafana", "datagrip": "datagrip", "excel": "excel",
    "trino-cli": "trino-cli", "trino-python-client": "trino-python-client", "redash": "redash", "mode": "mode",
    "hex": "hex", "sigma": "sigma",
}
# (regex on user_agent, driver name); first match wins; group "v" is the version
_DRIVERS = [
    (re.compile(r"^trino[- ]jdbc(?: driver)?/(?P<v>[\w.\-]+)", re.I), "trino-jdbc"),
    (re.compile(r"^starburst[- ]jdbc(?: driver)?/(?P<v>[\w.\-]+)", re.I), "starburst-jdbc"),
    (re.compile(r"^trino[- ]python[- ]client/(?P<v>[\w.\-]+)", re.I), "trino-python-client"),
    (re.compile(r"^trino[- ]cli/(?P<v>[\w.\-]+)", re.I), "trino-cli"),
    (re.compile(r"^trino[- ]go[- ]client/?(?P<v>[\w.\-]*)", re.I), "trino-go-client"),
    (re.compile(r"^trino[- ]rust[- ]client/?(?P<v>[\w.\-]*)", re.I), "trino-rust-client"),
    (re.compile(r"^(?:trino|starburst)[- ]odbc(?: driver)?/?(?P<v>[\w.\-]*)", re.I), "trino-odbc"),
    (re.compile(r"^dbt-trino/(?P<v>[\w.\-]+)", re.I), "dbt-trino"),
    (re.compile(r"^python-httpx/(?P<v>[\w.\-]+)", re.I), "python-httpx"),
    (re.compile(r"^python-requests/(?P<v>[\w.\-]+)", re.I), "python-requests"),
    (re.compile(r"^curl/(?P<v>[\w.\-]+)", re.I), "curl"),
    (re.compile(r"^console-tests", re.I), "console"),
]


def driver_of(user_agent: str | None) -> tuple[str, str]:
    """(driver, version): `Trino Python Client/0.341.0` -> ('trino-python-client', '0.341.0')."""
    ua = (user_agent or "").strip()
    if not ua:
        return "unknown", ""
    for rx, name in _DRIVERS:
        m = rx.match(ua)
        if m:
            return name, (m.groupdict().get("v") or "")[:30]
    head = ua.split(" ", 1)[0]
    name, _, ver = head.partition("/")
    return (name.lower()[:40] or "unknown"), ver[:30]


def tool_of(source: str | None, user_agent: str | None = None) -> str:
    """Normalised client tool. Console features keep their id: `console/editor`."""
    src = (source or "").strip().lower()
    if src.startswith("console-"):
        return "console/" + src[len("console-"):][:40]
    if src == "console":
        return "console"
    for key, tool in KNOWN_TOOLS.items():
        if key in src:
            return tool
    if src:
        return src.split("/", 1)[0].split(" ", 1)[0][:40]
    driver, _ = driver_of(user_agent)
    return driver if driver != "unknown" else "unknown"


def tool_family(tool: str) -> str:
    """Collapse every `console/<feature>` into one `trino-console` family for adoption charts."""
    return "trino-console" if tool == "console" or tool.startswith("console/") else tool


def major(version: str) -> str:
    """`0.341.0` -> `0.341`, `484` -> `484`, `4xx`-style versions keep their first two parts."""
    parts = [p for p in re.split(r"[.\-]", version or "") if p]
    return ".".join(parts[:2]) if len(parts) > 1 and parts[0] == "0" else (parts[0] if parts else "")
