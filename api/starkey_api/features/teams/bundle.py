"""Bundle provider 'teams' (order 15): teams, members and mappings by NAME, deterministic JSON."""

from __future__ import annotations

import json
from typing import Any

from starkey_api.core.bundles import ApplyResult, BundleFile, PlanItem, dump_json

from .resolution import validate_mapping
from .service import TeamsError, TeamsService

TEAMS_PATH = "teams/teams.json"
MEMBERS_PATH = "teams/members.json"
MAPPINGS_PATH = "teams/mappings.json"
SKIP_ACTIONS = frozenset({"noop", "blocked", "conflict"})


def _num(v: Any) -> float | None:
    return None if v is None else float(v)


def _team_out(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": r["name"],
        "cost_center": r.get("cost_center"),
        "monthly_budget_usd": _num(r.get("monthly_budget_usd")),
        "oncall": r.get("oncall"),
    }


def _read_list(files: dict[str, bytes], path: str) -> list[dict[str, Any]]:
    raw = files.get(path)
    if raw is None:
        return []
    data = json.loads(raw.decode("utf-8") if isinstance(raw, bytes | bytearray) else raw)
    if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
        raise ValueError(f"{path} must be a JSON list of objects")
    return data


class TeamsBundleProvider:
    id = "teams"
    order = 15

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        rows = await TeamsService(ctx).export_rows()
        return [
            BundleFile(TEAMS_PATH, dump_json([_team_out(r) for r in rows["teams"]])),
            BundleFile(
                MEMBERS_PATH,
                dump_json(
                    [{"team": r["team"], "user_name": r["user_name"], "role": r["role"]} for r in rows["members"]]
                ),
            ),
            BundleFile(
                MAPPINGS_PATH,
                dump_json(
                    [
                        {
                            "team": r["team"],
                            "match_type": r["match_type"],
                            "pattern": r["pattern"],
                            "priority": int(r["priority"]),
                        }
                        for r in rows["mappings"]
                    ]
                ),
            ),
        ]

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        try:
            want_teams = _read_list(files, TEAMS_PATH)
            want_members = _read_list(files, MEMBERS_PATH)
            want_mappings = _read_list(files, MAPPINGS_PATH)
        except (ValueError, UnicodeDecodeError) as e:
            return [PlanItem("teams:invalid", "teams", "file", "teams", "blocked", f"invalid bundle file: {e}")]

        live = await TeamsService(ctx).export_rows()
        live_teams = {r["name"]: _team_out(r) for r in live["teams"]}
        live_members = {(r["team"], r["user_name"]): r["role"] for r in live["members"]}
        live_mappings = {(r["team"], r["match_type"], r["pattern"], int(r["priority"])) for r in live["mappings"]}

        items: list[PlanItem] = []
        known = set(live_teams)
        for t in want_teams:
            name = str(t.get("name") or "").strip()
            if not name:
                items.append(PlanItem("team:?", "teams", "team", "", "blocked", "team without a name"))
                continue
            known.add(name)
            payload = {
                "name": name,
                "cost_center": t.get("cost_center"),
                "monthly_budget_usd": _num(t.get("monthly_budget_usd")),
                "oncall": t.get("oncall"),
            }
            if name not in live_teams:
                action, summary = "create", f"create team {name}"
            elif live_teams[name] != payload:
                action, summary = "update", f"update team {name}"
            else:
                action, summary = "noop", f"team {name} unchanged"
            items.append(PlanItem(f"team:{name}", "teams", "team", name, action, summary, payload=payload))

        for m in want_members:
            team, user = str(m.get("team") or ""), str(m.get("user_name") or "")
            role = str(m.get("role") or "viewer")
            item_id = f"member:{team}:{user}"
            if team not in known:
                items.append(PlanItem(item_id, "teams", "member", user, "blocked", f"team {team!r} not found"))
                continue
            payload = {"team": team, "user_name": user, "role": role}
            key = (team, user)
            if key not in live_members:
                action, summary = "create", f"add {user} to {team} as {role}"
            elif live_members[key] != role:
                action, summary = "update", f"set {user} role in {team} to {role}"
            else:
                action, summary = "noop", f"{user} in {team} unchanged"
            items.append(PlanItem(item_id, "teams", "member", user, action, summary, payload=payload))

        for x in want_mappings:
            team = str(x.get("team") or "")
            match_type, pattern = str(x.get("match_type") or ""), str(x.get("pattern") or "")
            priority = int(x.get("priority", 100))
            name = f"{match_type}:{pattern}"
            item_id = f"mapping:{team}:{match_type}:{pattern}:{priority}"
            if team not in known:
                items.append(PlanItem(item_id, "teams", "mapping", name, "blocked", f"team {team!r} not found"))
                continue
            err = validate_mapping(match_type, pattern)
            if err:
                items.append(PlanItem(item_id, "teams", "mapping", name, "blocked", err))
                continue
            payload = {"team": team, "match_type": match_type, "pattern": pattern, "priority": priority}
            if (team, match_type, pattern, priority) in live_mappings:
                action, summary = "noop", f"mapping {name} unchanged"
            else:
                action, summary = "create", f"add mapping {name} -> {team}"
            items.append(PlanItem(item_id, "teams", "mapping", name, action, summary, payload=payload))
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        if item.action in SKIP_ACTIONS:
            return ApplyResult(status="skipped", message=item.summary)
        svc = TeamsService(ctx)
        p = item.payload
        try:
            if item.kind == "team":
                if item.action == "create":
                    await svc.create_team(p["name"], p.get("cost_center"), p.get("monthly_budget_usd"), p.get("oncall"))
                else:
                    row = await svc.team_by_name(p["name"])
                    await svc.update_team(
                        int(row["id"]), {k: p.get(k) for k in ("cost_center", "monthly_budget_usd", "oncall")}
                    )
            elif item.kind == "member":
                await svc.upsert_member(p["team"], p["user_name"], p["role"])
            elif item.kind == "mapping":
                await svc.create_mapping(p["team"], p["match_type"], p["pattern"], int(p["priority"]))
            else:
                return ApplyResult(status="skipped", message=f"unknown kind {item.kind}")
        except TeamsError as e:
            return ApplyResult(status="failed", message=str(e))
        return ApplyResult(status="ok", message=item.summary)
