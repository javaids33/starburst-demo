from datetime import UTC, datetime, timedelta

import pytest

from console_api.core.comments import merge_tail, split_tail, strip_tail
from console_api.core.tags import console_tags, parse_tags
from console_api.core.timeparse import parse_since


def test_merge_tail_keeps_text_and_keys():
    out = merge_tail('Orders [console:{"mv":true}]', {"owner": "a"})
    assert out == 'Orders [console:{"mv":true,"owner":"a"}]'
    assert split_tail(out) == ("Orders", {"mv": True, "owner": "a"})
    assert merge_tail(out, {}) == out  # stable round trip


def test_merge_remove_and_none():
    c = merge_tail("x", {"b": 1, "a": 2})
    assert c == 'x [console:{"a":2,"b":1}]'
    assert merge_tail(c, {"a": None}) == 'x [console:{"b":1}]'
    assert merge_tail(c, {}, remove=("a", "b")) == "x"
    assert strip_tail(c) == "x"
    assert split_tail(None) == ("", {})
    assert merge_tail(None, {"a": 1}) == '[console:{"a":1}]'
    assert split_tail("no tail") == ("no tail", {})
    assert split_tail("bad [console:{oops}]")[1] == {}


def test_tags():
    assert console_tags("jobs", job="7", run="r1", skip=None) == ["console", "feature:jobs", "job:7", "run:r1"]
    assert parse_tags(["team:data", "prod", "a:b:c"]) == {"team": "data", "prod": True, "a": "b:c"}


def test_parse_since():
    now = datetime(2026, 1, 10, tzinfo=UTC)
    assert parse_since("1h", now) == now - timedelta(hours=1)
    assert parse_since("7d", now) == now - timedelta(days=7)
    assert parse_since("2026-01-01T00:00:00Z").tzinfo is not None
    assert parse_since("2026-01-01").tzinfo is not None
    with pytest.raises(ValueError):
        parse_since("yesterday")
