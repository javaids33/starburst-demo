#!/usr/bin/env python3
"""Idempotent demo configuration seeder.

Reads deploy/seed/demo_config.yaml and applies it over the control-plane HTTP API
(X-Console-User: admin). Every item is matched on its natural key; missing items are
created, drifted items are updated, and everything else is left untouched, so a second
run makes no changes.

Sections are skipped when GET /api/v1/features does not report the feature as installed
(status "ok"), so the script can be re-run after later feature gates are installed.

Usage:
    python scripts/seed/demo_config.py                       # apply to http://localhost:8700
    python scripts/seed/demo_config.py --api http://host:8700 --dry-run
    python scripts/seed/demo_config.py --only teams,contacts

Exit status is 1 when any request failed (the remaining sections still run).
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = ROOT / "deploy" / "seed" / "demo_config.yaml"
TIMEOUT_S = 30


class ApiError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class Api:
    """Minimal JSON client over urllib (no third-party HTTP dependency)."""

    def __init__(self, base: str, user: str) -> None:
        self.base = base.rstrip("/")
        self.user = user

    def call(self, method: str, path: str, body: Any = None, timeout: float = TIMEOUT_S) -> Any:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            self.base + path,
            data=data,
            method=method,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "X-Console-User": self.user,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                detail = json.loads(raw).get("detail", raw.decode("utf-8", "replace"))
            except (ValueError, AttributeError):
                detail = raw.decode("utf-8", "replace")
            raise ApiError(e.code, str(detail)) from None
        except urllib.error.URLError as e:
            raise ApiError(0, f"connection failed: {e.reason}") from None
        if not raw:
            return None
        return json.loads(raw)

    def get(self, path: str) -> Any:
        return self.call("GET", path)


@dataclass
class Section:
    """Counters and messages for one config section."""

    name: str
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: str | None = None
    errors: list[str] = field(default_factory=list)

    @property
    def changes(self) -> int:
        return self.created + self.updated


def _team_drift(cur: dict[str, Any], want: dict[str, Any]) -> bool:
    """Compare a team row with the wanted values; the API returns budgets as decimal strings."""

    def norm(k: str, v: Any) -> Any:
        if k == "monthly_budget_usd" and v is not None:
            return float(v)
        return v

    return any(norm(k, cur.get(k)) != norm(k, v) for k, v in want.items())


class Seeder:
    def __init__(self, api: Api, cfg: dict[str, Any], *, dry_run: bool) -> None:
        self.api = api
        self.cfg = cfg
        self.dry_run = dry_run
        self.installed: set[str] = set()

    # ------------------------------------------------------------- write helpers
    def _write(
        self, sec: Section, label: str, method: str, path: str, body: Any, verb: str
    ) -> None:
        """Perform (or, in dry-run, announce) one write and count it against the section."""
        if self.dry_run:
            print(f"    would {verb} {label}")
        else:
            try:
                self.api.call(method, path, body)
            except ApiError as e:
                sec.errors.append(f"{label}: {e}")
                print(f"    ERROR {label}: {e}")
                return
            print(f"    {verb} {label}")
        if verb == "create":
            sec.created += 1
        else:
            sec.updated += 1

    def _items(self, path: str) -> list[dict[str, Any]]:
        res = self.api.get(path)
        return list(res.get("items", []) if isinstance(res, dict) else res or [])

    # ------------------------------------------------------------------- sections
    def teams(self, sec: Section) -> None:
        data = self._teams_data()
        existing = {t["name"]: t for t in self._items("/api/v1/teams")}
        for t in data.get("teams", []):
            want = {
                "cost_center": t.get("cost_center"),
                "monthly_budget_usd": t.get("monthly_budget_usd"),
                "oncall": t.get("oncall"),
            }
            cur = existing.get(t["name"])
            if cur is None:
                self._write(
                    sec,
                    f"team {t['name']}",
                    "POST",
                    "/api/v1/teams",
                    {"name": t["name"], **want},
                    "create",
                )
            elif _team_drift(cur, want):
                self._write(
                    sec,
                    f"team {t['name']}",
                    "PUT",
                    f"/api/v1/teams/{cur['id']}",
                    want,
                    "update",
                )
            else:
                sec.unchanged += 1

        members = {
            (m["team"], m["user_name"]): m for m in self._items("/api/v1/teams/members")
        }
        for m in data.get("members", []):
            cur = members.get((m["team"], m["user_name"]))
            label = f"member {m['user_name']} -> {m['team']} ({m['role']})"
            if cur is None or cur.get("role") != m["role"]:
                verb = "create" if cur is None else "update"
                self._write(sec, label, "POST", "/api/v1/teams/members", m, verb)
            else:
                sec.unchanged += 1

        mappings = {
            (m["team"], m["match_type"], m["pattern"]): m
            for m in self._items("/api/v1/teams/mappings")
        }
        for m in data.get("mappings", []):
            key = (m["team"], m["match_type"], m["pattern"])
            label = f"mapping {m['match_type']}={m['pattern']} -> {m['team']}"
            if key in mappings:
                sec.unchanged += 1
            else:
                self._write(sec, label, "POST", "/api/v1/teams/mappings", m, "create")

    def contacts(self, sec: Section) -> None:
        fields = ("owner", "team", "oncall", "support_channel")
        for c in self.cfg.get("contacts", []):
            path = f"/api/v1/gov_tags/objects/{urllib.parse.quote(c['fqn'])}/contacts"
            want = {k: c.get(k) for k in fields}
            cur = self.api.get(path) or {}
            if all(cur.get(k) == v for k, v in want.items()):
                sec.unchanged += 1
            else:
                self._write(sec, f"contacts {c['fqn']}", "PUT", path, want, "update")

    def tags(self, sec: Section) -> None:
        for t in self.cfg.get("tags", []):
            path = f"/api/v1/gov_tags/objects/{urllib.parse.quote(t['fqn'])}/tags"
            cur = {r["key"]: r["value"] for r in self._items(path)}
            if cur.get(t["key"]) == t["value"]:
                sec.unchanged += 1
            else:
                body = {"key": t["key"], "value": t["value"], "source": "manual"}
                verb = "create" if t["key"] not in cur else "update"
                self._write(
                    sec,
                    f"tag {t['key']}={t['value']} on {t['fqn']}",
                    "PUT",
                    path,
                    body,
                    verb,
                )

    def notify(self, sec: Section) -> None:
        nc = self.cfg.get("notify", {})
        oncall = {t["name"]: t.get("oncall") for t in self._teams_data()["teams"]}
        channels = {c["name"]: c for c in self._items("/api/v1/notify/channels")}
        for team in nc.get("channel_teams", []):
            wanted = [
                (
                    f"{team}-webhook",
                    "webhook",
                    {"url": f"{nc.get('webhook_base', '')}/{team}"},
                ),
                (
                    f"{team}-email",
                    "email",
                    {"recipients": [oncall[team]] if oncall.get(team) else []},
                ),
            ]
            for name, ctype, config in wanted:
                cur = channels.get(name)
                if cur is None:
                    body = {
                        "name": name,
                        "type": ctype,
                        "team": team,
                        "config": config,
                        "enabled": True,
                    }
                    self._write(
                        sec,
                        f"channel {name}",
                        "POST",
                        "/api/v1/notify/channels",
                        body,
                        "create",
                    )
                elif cur.get("type") == ctype and cur.get("team") == team:
                    sec.unchanged += 1
                else:
                    body = {"type": ctype, "team": team, "config": config}
                    self._write(
                        sec,
                        f"channel {name}",
                        "PATCH",
                        f"/api/v1/notify/channels/{cur['id']}",
                        body,
                        "update",
                    )

        routes = self._items("/api/v1/notify/routes")
        for r in nc.get("routes", []):
            if any(
                x.get("priority") == r["priority"] and x.get("target") == r["target"]
                for x in routes
            ):
                sec.unchanged += 1
                continue
            body = {
                "priority": r["priority"],
                "target": r["target"],
                "match": r.get("match", {}),
                "throttle_minutes": r.get("throttle_minutes", 30),
                "enabled": True,
            }
            label = f"route {r['name']} (priority {r['priority']})"
            self._write(sec, label, "POST", "/api/v1/notify/routes", body, "create")

    def _teams_data(self) -> dict[str, Any]:
        path = ROOT / self.cfg.get("teams_file", "deploy/seed/teams.json")
        return json.loads(path.read_text(encoding="utf-8"))

    def freshness_sla(self, sec: Section) -> None:
        existing = {
            (s["fqn"], s["kind"]): s for s in self._items("/api/v1/freshness_sla/slas")
        }
        for s in self.cfg.get("freshness_sla", []):
            body = {k: v for k, v in s.items() if v is not None}
            body.setdefault("tz", "UTC")
            cur = existing.get((s["fqn"], s["kind"]))
            label = f"sla {s['kind']} on {s['fqn']}"
            if cur is None:
                self._write(
                    sec, label, "POST", "/api/v1/freshness_sla/slas", body, "create"
                )
                continue
            want = {
                k: body[k]
                for k in ("tz", "owner", "grace_minutes", "max_age_minutes")
                if k in body
            }
            drift = any(cur.get(k) != v for k, v in want.items())
            if "deadline_time" in body:
                drift = (
                    drift
                    or str(cur.get("deadline_time") or "")[:5]
                    != str(body["deadline_time"])[:5]
                )
            if drift:
                self._write(
                    sec,
                    label,
                    "PUT",
                    f"/api/v1/freshness_sla/slas/{cur['id']}",
                    body,
                    "update",
                )
            else:
                sec.unchanged += 1

    def quality_checks(self, sec: Section) -> None:
        existing = {
            (c["fqn"], c["name"]): c
            for c in self._items("/api/v1/quality_checks/checks?limit=1000")
        }
        for q in self.cfg.get("quality_checks", []):
            cur = existing.get((q["fqn"], q["name"]))
            label = f"check {q['name']} on {q['fqn']}"
            if cur is None:
                self._write(
                    sec, label, "POST", "/api/v1/quality_checks/checks", q, "create"
                )
                continue
            if (
                cur.get("kind"),
                cur.get("params") or {},
                cur.get("severity"),
                cur.get("owner"),
            ) == (q["kind"], q.get("params") or {}, q.get("severity"), q.get("owner")):
                sec.unchanged += 1
            else:
                self._write(
                    sec,
                    label,
                    "PUT",
                    f"/api/v1/quality_checks/checks/{cur['id']}",
                    q,
                    "update",
                )

    def impact(self, sec: Section) -> None:
        existing = {
            c["name"]: c for c in self._items("/api/v1/impact_analysis/consumers")
        }
        for c in self.cfg.get("impact_consumers", []):
            cur = existing.get(c["name"])
            label = f"consumer {c['name']}"
            if cur is None:
                self._write(
                    sec, label, "POST", "/api/v1/impact_analysis/consumers", c, "create"
                )
            elif all(cur.get(k) == v for k, v in c.items()):
                sec.unchanged += 1
            else:
                self._write(
                    sec,
                    label,
                    "PUT",
                    f"/api/v1/impact_analysis/consumers/{cur['id']}",
                    c,
                    "update",
                )

    def products(self, sec: Section) -> None:
        existing = {p["name"]: p for p in self._items("/api/v1/usage/products")}
        for p in self.cfg.get("products", []):
            cur = existing.get(p["name"])
            label = f"product {p['name']}"
            if cur is None:
                self._write(sec, label, "POST", "/api/v1/usage/products", p, "create")
                continue
            detail = self.api.get(f"/api/v1/usage/products/{cur['id']}")
            members = sorted(detail.get("members") or [])
            if (cur.get("owner"), cur.get("tag"), cur.get("description")) == (
                p.get("owner"),
                p.get("tag"),
                p.get("description"),
            ) and members == sorted(p.get("members", [])):
                sec.unchanged += 1
            else:
                self._write(
                    sec,
                    label,
                    "PUT",
                    f"/api/v1/usage/products/{cur['id']}",
                    p,
                    "update",
                )

    def subscriptions(self, sec: Section) -> None:
        existing = {
            (s.get("subject_fqn"), s.get("subscriber")): s
            for s in self._items("/api/v1/subscriptions/subs")
        }
        for s in self.cfg.get("subscriptions", []):
            if (s["subject_fqn"], s["subscriber"]) in existing:
                sec.unchanged += 1
            else:
                label = f"subscription {s['subscriber']} on {s['subject_fqn']}"
                self._write(
                    sec, label, "POST", "/api/v1/subscriptions/subs", s, "create"
                )

    def health_score(self, sec: Section) -> None:
        body = self.cfg.get("health_score", {})
        cur = self.api.get("/api/v1/health_score/settings") or {}
        if cur.get("weights") == body.get("weights"):
            sec.unchanged += 1
        else:
            self._write(
                sec,
                "health_score weights",
                "PUT",
                "/api/v1/health_score/settings",
                body,
                "update",
            )

    def gov_audience(self, sec: Section) -> None:
        policy = self.cfg.get("gov_audience_flagging", {}).get("policy", {})
        items = [{"sensitivity": k, "max_audience_scope": v} for k, v in policy.items()]
        cur = {
            r.get("sensitivity"): r.get("max_audience_scope")
            for r in self._items("/api/v1/gov_audience_flagging/policy")
        }
        if cur == policy:
            sec.unchanged += 1
        else:
            self._write(
                sec,
                "gov audience policy",
                "PUT",
                "/api/v1/gov_audience_flagging/policy",
                {"items": items},
                "update",
            )

    # ------------------------------------------------------------------ driver
    def load_features(self) -> None:
        feats = self.api.get("/api/v1/features") or []
        self.installed = {f["id"] for f in feats if f.get("status") == "ok"}

    def run(self, only: set[str] | None) -> list[Section]:
        plan: list[tuple[str, str, Callable[[Section], None]]] = [
            ("teams", "teams", self.teams),
            ("contacts", "gov_tags", self.contacts),
            ("tags", "gov_tags", self.tags),
            ("notify", "notify", self.notify),
            ("freshness_sla", "freshness_sla", self.freshness_sla),
            ("quality_checks", "quality_checks", self.quality_checks),
            ("impact", "impact_analysis", self.impact),
            ("products", "usage", self.products),
            ("subscriptions", "subscriptions", self.subscriptions),
            ("health_score", "health_score", self.health_score),
            ("gov_audience", "gov_audience_flagging", self.gov_audience),
        ]
        out: list[Section] = []
        for name, feature, fn in plan:
            if only and name not in only:
                continue
            sec = Section(name)
            out.append(sec)
            if feature not in self.installed:
                sec.skipped = f"feature {feature!r} not installed"
                print(f"[{name}] skipped: {sec.skipped}")
                continue
            print(f"[{name}]")
            try:
                fn(sec)
            except ApiError as e:
                sec.errors.append(str(e))
                print(f"    ERROR {e}")
        return out


def summarize(sections: list[Section]) -> int:
    print("\nsummary")
    failed = 0
    for s in sections:
        if s.skipped:
            print(f"  {s.name:<16} skipped ({s.skipped})")
            continue
        print(
            f"  {s.name:<16} created={s.created} updated={s.updated} unchanged={s.unchanged} errors={len(s.errors)}"
        )
        failed += len(s.errors)
    changes = sum(s.changes for s in sections)
    print(f"changes={changes} errors={failed}")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    p.add_argument("--api", help="API base url (default from config)")
    p.add_argument("--user", help="X-Console-User value (default from config, admin)")
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would change without writing",
    )
    p.add_argument("--only", help="comma-separated section names to run")
    args = p.parse_args(argv)

    cfg = yaml.safe_load(args.config.read_text(encoding="utf-8")) or {}
    api = Api(
        args.api or cfg.get("api_url", "http://localhost:8700"),
        args.user or cfg.get("user", "admin"),
    )
    seeder = Seeder(api, cfg, dry_run=args.dry_run)
    try:
        seeder.load_features()
    except ApiError as e:
        print(f"cannot reach the API at {api.base}: {e}", file=sys.stderr)
        return 1
    only = {s.strip() for s in args.only.split(",") if s.strip()} if args.only else None
    return summarize(seeder.run(only))


if __name__ == "__main__":
    sys.exit(main())
