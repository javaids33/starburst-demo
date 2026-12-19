"""Frozen contract helpers for dependents' tests.

GOLDEN_INHERITANCE: each case has `contacts` ({fqn: {field: value}}, rows in gov_tags_contacts), `defaults`
(settings defaults, {field: value}), `fqn` and `expected` ({field: {"value", "inherited_from"}}; fields with no
value anywhere are absent). `inherited_from` is the fqn that supplied the value, 'settings' for a default, and
equals `fqn` when the value is set on the object itself. Resolution is per field: column > table > schema >
catalog > settings default.
"""

from __future__ import annotations

from typing import Any

CONTACT_FIELDS = ("owner", "team", "oncall", "support_channel")

GOLDEN_INHERITANCE: list[dict[str, Any]] = [
    {
        "name": "table inherits from schema",
        "contacts": {"iceberg.demo": {"owner": "alice", "team": "data-eng"}},
        "defaults": {},
        "fqn": "iceberg.demo.t",
        "expected": {
            "owner": {"value": "alice", "inherited_from": "iceberg.demo"},
            "team": {"value": "data-eng", "inherited_from": "iceberg.demo"},
        },
    },
    {
        "name": "per-field override",
        "contacts": {
            "iceberg.demo": {"owner": "alice", "team": "data-eng", "oncall": "pager-a"},
            "iceberg.demo.t": {"owner": "bob"},
        },
        "defaults": {},
        "fqn": "iceberg.demo.t",
        "expected": {
            "owner": {"value": "bob", "inherited_from": "iceberg.demo.t"},
            "team": {"value": "data-eng", "inherited_from": "iceberg.demo"},
            "oncall": {"value": "pager-a", "inherited_from": "iceberg.demo"},
        },
    },
    {
        "name": "column > table > catalog, then settings default",
        "contacts": {
            "iceberg": {"owner": "cat-owner"},
            "iceberg.demo.t": {"team": "t-team"},
            "iceberg.demo.t.c": {"owner": "col-owner"},
        },
        "defaults": {"support_channel": "#data-help"},
        "fqn": "iceberg.demo.t.c",
        "expected": {
            "owner": {"value": "col-owner", "inherited_from": "iceberg.demo.t.c"},
            "team": {"value": "t-team", "inherited_from": "iceberg.demo.t"},
            "support_channel": {"value": "#data-help", "inherited_from": "settings"},
        },
    },
    {
        "name": "sibling prefix does not match",
        "contacts": {"iceberg.demo": {"owner": "alice"}},
        "defaults": {},
        "fqn": "iceberg.demo2.t",
        "expected": {},
    },
]
