"""S9.chargeback: the report hides platform/acceptance/accept_* teams by default (hide_internal)."""

import pytest

pytestmark = pytest.mark.acceptance
P = "/api/v1/chargeback/report"


def _internal(team: str) -> bool:
    t = team.lower()
    return t == "platform" or t.startswith("accept")


def test_hide_internal_default_on(api):
    on = api.json_ok("GET", P)
    off = api.json_ok("GET", f"{P}?hide_internal=false")
    assert on["hide_internal"] is True and off["hide_internal"] is False
    assert not any(_internal(r["team"]) for r in on["rows"])
    assert on["totals"]["idle"] == pytest.approx(off["totals"]["idle"], abs=0.01)
    assert on["totals"]["cluster"] <= off["totals"]["cluster"] + 0.01
