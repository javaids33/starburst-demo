"""Pure health-score maths (no I/O)."""

from __future__ import annotations

from typing import Any

DEFAULT_WEIGHTS = {"freshness": 0.4, "quality": 0.4, "reliability": 0.2}
NEUTRAL = 70.0
FRESHNESS_BY_STATE = {"ok": 100.0, "at_risk": 60.0, "breached": 0.0}
INCIDENT_PENALTY = 20.0


def clamp(v: float) -> float:
    return max(0.0, min(100.0, v))


def normalize_weights(raw: dict[str, Any] | None) -> dict[str, float]:
    """Return non-negative weights summing to 1; fall back to defaults when unusable."""
    out: dict[str, float] = {}
    for k, d in DEFAULT_WEIGHTS.items():
        try:
            v = float((raw or {}).get(k, d))
        except (TypeError, ValueError):
            v = d
        out[k] = max(0.0, v)
    total = sum(out.values())
    if total <= 0:
        return dict(DEFAULT_WEIGHTS)
    return {k: v / total for k, v in out.items()}


HELD_PENALTY = 15.0
UPSTREAM_CAP = FRESHNESS_BY_STATE["at_risk"]


def freshness_component(
    state: str | None, upstream_breached: int = 0, held: bool = False
) -> tuple[float, list[str]]:
    if state in FRESHNESS_BY_STATE:
        score, flags = FRESHNESS_BY_STATE[state], []
    else:
        score, flags = NEUTRAL, ["no_sla"] if state is None else ["freshness_unknown"]
    # A breached upstream SLA or a DAG node held for an upstream means this table is about to go (or is) stale.
    if upstream_breached:
        score = min(score, UPSTREAM_CAP)
        flags.append("upstream_breached")
    if held:
        score = min(score, UPSTREAM_CAP)
        flags.append("held_by_upstream")
    return score, flags


def quality_component(pass_rate: float | None, checks: int | None) -> tuple[float, list[str]]:
    if not checks:
        return NEUTRAL, ["no_checks"]
    if pass_rate is None:
        return NEUTRAL, ["no_check_runs"]
    return clamp(float(pass_rate)), []


def reliability_component(
    writes: int, failed: int, open_incident: bool, held: bool = False
) -> tuple[float, list[str]]:
    flags: list[str] = []
    ratio = (failed / writes) if writes else 0.0
    score = (1.0 - ratio) * 100.0
    if open_incident:
        score -= INCIDENT_PENALTY
        flags.append("open_incident")
    if held:
        score -= HELD_PENALTY
    if failed:
        flags.append("write_failures")
    return clamp(score), flags


def combine(f: float, q: float, r: float, weights: dict[str, float]) -> float:
    w = normalize_weights(weights)
    return round(clamp(f * w["freshness"] + q * w["quality"] + r * w["reliability"]), 2)


def score_table(
    *,
    sla_state: str | None,
    checks: int | None,
    pass_rate: float | None,
    writes: int,
    failed: int,
    open_incident: bool,
    queries_30d: float,
    weights: dict[str, float],
    upstream_breached: list[str] | None = None,
    held: bool = False,
) -> dict[str, Any]:
    ub = list(upstream_breached or [])
    f, ff = freshness_component(sla_state, len(ub), held)
    q, qf = quality_component(pass_rate, checks)
    r, rf = reliability_component(writes, failed, open_incident, held)
    flags = [*ff, *qf, *rf]
    return {
        "score": combine(f, q, r, weights),
        "freshness_score": f,
        "quality_score": q,
        "reliability_score": r,
        "usage_weight": float(queries_30d or 0),
        "flags": flags,
        "details": {
            "sla_state": sla_state,
            "checks": checks or 0,
            "pass_rate": None if pass_rate is None else float(pass_rate),
            "writes_7d": writes,
            "failed_writes_7d": failed,
            "open_incident": open_incident,
            "upstream_breached": ub,
            "held": held,
            "weights": normalize_weights(weights),
        },
    }


def product_score(members: list[dict[str, Any]]) -> dict[str, Any]:
    """Usage-weighted mean of member scores plus the worst member. Members: {fqn, score, usage_weight}."""
    if not members:
        return {"score": None, "worst": None, "members": 0}
    total_w = sum(max(0.0, float(m.get("usage_weight") or 0)) for m in members)
    if total_w > 0:
        mean = sum(m["score"] * max(0.0, float(m.get("usage_weight") or 0)) for m in members) / total_w
    else:
        mean = sum(m["score"] for m in members) / len(members)
    worst = min(members, key=lambda m: m["score"])
    return {"score": round(mean, 2), "worst": {"fqn": worst["fqn"], "score": worst["score"]}, "members": len(members)}
