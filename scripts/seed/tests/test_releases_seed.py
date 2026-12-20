from datetime import UTC, datetime

import releases


def test_tomorrow_6utc():
    assert releases.tomorrow_6utc(datetime(2026, 12, 19, 22, 30, tzinfo=UTC)) == datetime(2026, 12, 20, 6, 0, tzinfo=UTC)
    assert releases.tomorrow_6utc(datetime(2026, 12, 31, 1, 0, tzinfo=UTC)) == datetime(2027, 1, 1, 6, 0, tzinfo=UTC)


def test_statements():
    assert releases.add_column_sql("iceberg.s.t", "c") == 'ALTER TABLE iceberg.s.t ADD COLUMN IF NOT EXISTS "c" varchar'
    sql = releases.replace_view_sql("iceberg.s.v", "SELECT a FROM t;\n")
    assert sql.startswith("CREATE OR REPLACE VIEW iceberg.s.v AS\nSELECT t.*, CURRENT_DATE AS as_of")
    assert "SELECT a FROM t\n) t" in sql


def test_upcoming_6utc():
    assert releases.upcoming_6utc(datetime(2026, 12, 19, 22, 30, tzinfo=UTC)) == datetime(2026, 12, 26, 6, 0, tzinfo=UTC)
    assert releases.upcoming_6utc(datetime(2026, 12, 28, 1, 0, tzinfo=UTC)) == datetime(2027, 1, 4, 6, 0, tzinfo=UTC)


def test_needs_reschedule():
    now = datetime(2026, 12, 19, 22, 0, tzinfo=UTC)
    assert releases.needs_reschedule(None, now)
    assert releases.needs_reschedule("2026-12-20T06:00:00Z", now)
    assert releases.needs_reschedule("2026-12-21T21:59:00Z", now)
    assert not releases.needs_reschedule("2026-12-21T22:00:00Z", now)
    assert not releases.needs_reschedule("2026-12-26T06:00:00Z", now)


class FakeApi:
    def __init__(self, items):
        self.items, self.calls = items, []

    def get(self, path):
        return {"items": self.items}

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        return {"state": "scheduled", "risk": "low", "id": 99}


def test_ensure_scheduled_idempotent_and_reschedules(monkeypatch):
    soon = {"id": 2, "name": releases.SCHEDULED_NAME, "state": "scheduled", "window_start": "2000-01-01T06:00:00Z"}
    api = FakeApi([soon])
    releases.ensure_scheduled(api, lambda *_: None)
    assert api.calls[0][1] == "/api/v1/releases/2/schedule"
    assert api.calls[0][2]["window_start"] == releases.upcoming_6utc().isoformat()
    far = dict(soon, window_start=releases.upcoming_6utc().isoformat().replace("+00:00", "Z"))
    api = FakeApi([far])
    releases.ensure_scheduled(api, lambda *_: None)
    assert api.calls == []
