"""Pure routing helpers: route matching, channel ordering, validation. No I/O."""

from __future__ import annotations

import fnmatch
from typing import Any
from urllib.parse import urlparse

SEVERITIES = ("info", "warning", "critical")
CHANNEL_TYPES = ("webhook", "slack", "email", "inapp")
TARGETS = ("owner", "oncall", "support_channel", "team", "channel", "escalation")
# Contacts a target does not consult; used to warn when a route ignores a populated contact.
IGNORED_CONTACTS = {
    "team": ("oncall", "support_channel", "owner"),
    "channel": ("oncall", "support_channel", "owner"),
    "owner": ("oncall", "support_channel"),
    "oncall": (),
    "support_channel": (),
    "escalation": (),
}
MATCH_KEYS = frozenset({"kinds", "severity_min", "fqn_prefix", "tag_key", "tag_value", "team"})
# Delivery order inside a team: slack, webhook, email, inapp.
TYPE_ORDER = {"slack": 0, "webhook": 1, "email": 2, "inapp": 3}
DEFAULT_THROTTLE_MINUTES = 30


class NotifyError(Exception):
    status = 400


class NotifyNotFound(NotifyError):
    status = 404


class NotifyConflict(NotifyError):
    status = 409


class NotifyInvalid(NotifyError):
    status = 422


def severity_rank(sev: str | None) -> int:
    try:
        return SEVERITIES.index(sev or "info")
    except ValueError:
        return 0


def order_channels(channels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(channels, key=lambda c: (TYPE_ORDER.get(c.get("type"), 9), c.get("name") or ""))


def route_matches(
    match: dict[str, Any], *, kind: str, severity: str, fqn: str | None, tags: dict[str, Any] | None
) -> tuple[bool, str]:
    """Does a route's `match` accept this event? Returns (matched, human reason for the first failing/passing test)."""
    kinds = match.get("kinds") or []
    if kinds and kind not in kinds:
        return False, f"kind {kind!r} not in {kinds}"
    smin = match.get("severity_min")
    if smin and severity_rank(severity) < severity_rank(smin):
        return False, f"severity {severity} below {smin}"
    prefix = match.get("fqn_prefix")
    if prefix:
        f = (fqn or "").lower()
        p = str(prefix).lower().rstrip(".")
        if not (f == p or f.startswith(p + ".")):
            return False, f"fqn {fqn!r} does not start with {prefix!r}"
    tkey = match.get("tag_key")
    if tkey:
        if tags is None or tkey not in tags:
            return False, f"tag {tkey!r} not set"
        tval = match.get("tag_value")
        if tval not in (None, "") and str(tags[tkey]) != str(tval):
            return False, f"tag {tkey}={tags[tkey]!r}, wanted {tval!r}"
    return True, "all conditions match"


def validate_match(match: Any) -> dict[str, Any]:
    if match is None:
        return {}
    if not isinstance(match, dict):
        raise NotifyInvalid("match must be an object")
    unknown = set(match) - MATCH_KEYS
    if unknown:
        raise NotifyInvalid(f"unknown match keys: {sorted(unknown)}")
    out = dict(match)
    if "kinds" in out and not (isinstance(out["kinds"], list) and all(isinstance(k, str) for k in out["kinds"])):
        raise NotifyInvalid("match.kinds must be a list of strings")
    if out.get("severity_min") not in (None, *SEVERITIES):
        raise NotifyInvalid(f"match.severity_min must be one of {list(SEVERITIES)}")
    return out


def host_allowed(url: str, allowlist: list[str]) -> bool:
    """webhook_allowlist = host globs; empty allows everything (dev)."""
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return False
    if not allowlist:
        return True
    return any(fnmatch.fnmatch(host, pat.lower()) for pat in allowlist)


def validate_channel(type_: str, config: Any, allowlist: list[str], enabled: bool = True) -> dict[str, Any]:
    if type_ not in CHANNEL_TYPES:
        raise NotifyInvalid(f"type must be one of {list(CHANNEL_TYPES)}")
    if config is None:
        config = {}
    if not isinstance(config, dict):
        raise NotifyInvalid("config must be an object")
    cfg = dict(config)
    rec = cfg.get("recipients")
    if rec is not None and not (isinstance(rec, list) and all(isinstance(r, str) for r in rec)):
        raise NotifyInvalid("config.recipients must be a list of strings")
    if type_ in ("webhook", "slack"):
        url, url_env = cfg.get("url"), cfg.get("url_env")
        if not url and not url_env and enabled:  # a disabled channel may await its secret (bundle import)
            raise NotifyInvalid(f"{type_} channel needs config.url or config.url_env")
        if url and not host_allowed(str(url), allowlist):
            raise NotifyInvalid("webhook url host is not in the webhook_allowlist")
    if type_ == "email" and not cfg.get("recipients"):
        # recipients may also come per send(); a channel without any is allowed but useless on its own.
        cfg["recipients"] = []
    return cfg
