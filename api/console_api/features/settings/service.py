"""Settings service: preference validation and storage, SHOW SESSION listing, About data."""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any

from console_api import __version__
from console_api.core.db import Jsonb
from console_api.core.sqlsafe import validate_ident

SOURCE = "console-settings"
THEMES = ("system", "light", "dark")
FONT_MIN, FONT_MAX = 10, 24
MAX_SESSION_DEFAULTS = 200
MAX_VALUE_LEN = 256
DEFAULT_PREFS: dict[str, Any] = {
    "theme": "system",
    "default_catalog": None,
    "default_schema": None,
    "editor_font_size": 13,
    "session_defaults": {},
}
# Trino session property names: lowercase-ish identifiers, optionally catalog-qualified (iceberg.x).
_SESSION_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class PrefsError(ValueError):
    """Invalid preference value (mapped to HTTP 400 by the router)."""


def with_defaults(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Stored (explicit) prefs merged over the defaults."""
    out = deepcopy(DEFAULT_PREFS)
    for k, v in (raw or {}).items():
        if k in out:
            out[k] = v
    return out


async def load_raw(db: Any, user: str) -> dict[str, Any]:
    row = await db.fetchrow("SELECT prefs FROM settings_prefs WHERE user_name = %s", user)
    prefs = (row or {}).get("prefs") if row else None
    return dict(prefs) if isinstance(prefs, dict) else {}


async def save_raw(db: Any, user: str, raw: dict[str, Any]) -> None:
    await db.execute(
        "INSERT INTO settings_prefs (user_name, prefs, updated_at) VALUES (%s, %s, now()) "
        "ON CONFLICT (user_name) DO UPDATE SET prefs = EXCLUDED.prefs, updated_at = now()",
        user,
        Jsonb(raw),
    )


def _clean_session_defaults(value: dict[str, Any]) -> dict[str, str]:
    if len(value) > MAX_SESSION_DEFAULTS:
        raise PrefsError(f"too many session defaults (max {MAX_SESSION_DEFAULTS})")
    out: dict[str, str] = {}
    for name, raw in value.items():
        if not isinstance(name, str) or not _SESSION_NAME_RE.match(name):
            raise PrefsError(f"invalid session property name: {name!r}")
        if isinstance(raw, bool):
            text = "true" if raw else "false"
        elif isinstance(raw, (int, float, str)):
            text = str(raw).strip()
        else:
            raise PrefsError(f"session property {name} needs a scalar value")
        if not text or len(text) > MAX_VALUE_LEN or _CONTROL_RE.search(text):
            raise PrefsError(f"invalid value for session property {name}")
        out[name] = text
    return out


def apply_patch(raw: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Return the new stored prefs after applying `patch` (only keys present in patch change).

    A null value clears the key back to its default. Raises PrefsError on invalid values.
    """
    out = dict(raw)
    for key, value in patch.items():
        if key == "theme":
            if value is None:
                out.pop(key, None)
            elif value not in THEMES:
                raise PrefsError(f"theme must be one of {', '.join(THEMES)}")
            else:
                out[key] = value
        elif key in ("default_catalog", "default_schema"):
            if value is None or value == "":
                out.pop(key, None)
            else:
                try:
                    out[key] = validate_ident(str(value))
                except ValueError as e:
                    raise PrefsError(f"{key}: {e}") from e
        elif key == "editor_font_size":
            if value is None:
                out.pop(key, None)
            elif not isinstance(value, int) or isinstance(value, bool) or not FONT_MIN <= value <= FONT_MAX:
                raise PrefsError(f"editor_font_size must be an integer from {FONT_MIN} to {FONT_MAX}")
            else:
                out[key] = value
        elif key == "session_defaults":
            out[key] = _clean_session_defaults(value or {})
        else:
            raise PrefsError(f"unknown preference: {key}")
    return out


def unknown_session_names(names: list[str], known: set[str]) -> list[str]:
    return sorted(n for n in names if n not in known)


def session_rows_to_items(columns: list[str], rows: list[list[Any]]) -> list[dict[str, Any]]:
    """Map SHOW SESSION rows (Name, Value, Default, Type, Description) to dicts."""
    lowered = [c.lower() for c in columns]
    keys = ["name", "value", "default", "type", "description"]
    items: list[dict[str, Any]] = []
    for row in rows:
        if lowered and len(lowered) == len(row) and all(k in lowered for k in keys):
            item = {k: row[lowered.index(k)] for k in keys}
        else:
            item = dict(zip(keys, row, strict=False))
        items.append({k: ("" if item.get(k) is None else str(item.get(k))) for k in keys})
    return items


def filter_items(items: list[dict[str, Any]], q: str | None) -> list[dict[str, Any]]:
    needle = (q or "").strip().lower()
    if not needle:
        return items
    return [i for i in items if needle in i["name"].lower() or needle in i["description"].lower()]


def console_version() -> str:
    return __version__


def feature_rows(app_state: Any) -> list[dict[str, Any]]:
    states = getattr(app_state, "features", None) or {}
    out = []
    for fid, st in sorted(states.items()):
        out.append(
            {
                "id": fid,
                "title": getattr(st, "title", fid),
                "status": getattr(st, "status", "unknown"),
                "error": getattr(st, "error", None),
            }
        )
    return out
