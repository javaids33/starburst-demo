from console_api.features.releases import risk


def test_base_levels():
    assert risk.step_risk("add_column", True, 0, 0)[0] == "low"
    assert risk.step_risk("create_table", False, 0, 0)[0] == "low"
    assert risk.step_risk("replace_view", True, 0, 0)[0] == "medium"
    assert risk.step_risk("drop_column", True, 0, 0)[0] == "high"


def test_downstream_and_heat_escalate_breaking_changes():
    level, why = risk.step_risk("replace_view", True, 3, 0)
    assert level == "high" and "3 downstream" in why[0]
    level, why = risk.step_risk("replace_view", True, 3, 500)
    assert level == "critical"
    assert risk.step_risk("drop_table", True, 0, 500)[0] == "critical"
    # non-breaking changes are not escalated by downstream readers
    assert risk.step_risk("add_column", True, 9, 0)[0] == "low"
    # an object the release creates has no readers yet
    assert risk.step_risk("replace_view", False, 9, 999)[0] == "medium"


def test_worst_and_bump_cap():
    assert risk.worst(["low", "high", "medium"]) == "high"
    assert risk.worst([]) == "low"
    assert risk.bump("critical") == "critical"
