from console_api.features.health_score.worker import event_fqns


def test_event_fqns_from_incident_and_run():
    assert event_fqns({"fqn": "Iceberg.A.T"}) == {"iceberg.a.t"}
    assert event_fqns({"outputs": ["iceberg.a.mv"], "target_name": "x"}) == {"iceberg.a.mv"}
    assert event_fqns({"fqn": None}) == set()
