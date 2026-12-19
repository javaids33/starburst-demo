"""Loads deploy/seed/traffic.yaml and derives users, identities and teams.json."""
from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED_DIR = REPO_ROOT / "deploy" / "seed"
CONFIG_PATH = SEED_DIR / "traffic.yaml"
REGISTRY_PATH = SEED_DIR / "graph" / "registry.json"
TEAMS_PATH = SEED_DIR / "teams.json"


@dataclass(frozen=True)
class Identity:
    """Who runs a query and how it is labelled."""

    user: str
    team: str
    source: str
    app: str
    job: str

    @property
    def tags(self) -> list[str]:
        return [f"team:{self.team}", f"app:{self.app}", f"job:{self.job}", "prod"]

    @property
    def client_info(self) -> str:
        return json.dumps({"app": self.app, "group": self.team}, separators=(",", ":"))


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def all_users(cfg: dict[str, Any]) -> list[tuple[str, str]]:
    """[(user, team)] in config order."""
    return [(u, t["name"]) for t in cfg["teams"] for u in t["users"]]


def pick_identity(cfg: dict[str, Any], rng: random.Random, kind: str | None = None) -> Identity:
    """Pick a source (optionally one that favours `kind`), then a user of an allowed team."""
    sources = cfg["sources"]
    names = [n for n, s in sources.items() if kind is None or kind in s["kinds"]] or list(sources)
    # weight by how many times the source lists the kind, so 'point' favours app-orders
    weights = [(sources[n]["kinds"].count(kind) if kind else 1) or 1 for n in names]
    source = rng.choices(names, weights=weights)[0]
    spec = sources[source]
    teams = spec["teams"] or [t["name"] for t in cfg["teams"]]
    users = [(u, t) for u, t in all_users(cfg) if t in teams]
    user, team = rng.choice(users)
    return Identity(user, team, source, spec["app"], rng.choice(spec["jobs"]))


def build_teams_json(cfg: dict[str, Any]) -> dict[str, Any]:
    """Payload for deploy/seed/teams.json: teams, members and client_info_group mappings."""
    teams = [
        {
            "name": t["name"],
            "cost_center": t["cost_center"],
            "monthly_budget_usd": t["monthly_budget_usd"],
            "oncall": t["oncall"],
        }
        for t in cfg["teams"]
    ]
    members = [
        {"team": t["name"], "user_name": u, "role": "admin" if i == 0 else "editor"}
        for t in cfg["teams"]
        for i, u in enumerate(t["users"])
    ]
    mappings = [
        {"team": t["name"], "match_type": "client_info_group", "pattern": t["name"], "priority": 100}
        for t in cfg["teams"]
    ]
    return {"teams": teams, "members": members, "mappings": mappings}


def write_teams_json(cfg: dict[str, Any], path: Path = TEAMS_PATH) -> Path:
    path.write_text(json.dumps(build_teams_json(cfg), indent=2) + "\n", encoding="utf-8")
    return path


def load_registry(path: Path = REGISTRY_PATH) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))
