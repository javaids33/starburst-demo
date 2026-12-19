"""Live check against the running stack: integration marker, auto-skipped when the API on :8700 is down."""

from __future__ import annotations

import re

import httpx
import pytest

from console_api.features.metrics_export.exposition import CONTENT_TYPE

pytestmark = pytest.mark.integration

URL = "http://localhost:8700/api/v1/metrics_export/prometheus"
LINE_RE = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*(\{[^}]*\})? \S+$")


def test_live_exposition_is_valid_and_has_at_least_six_metrics():
    resp = httpx.get(URL, timeout=10)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == CONTENT_TYPE
    data = [ln for ln in resp.text.splitlines() if ln and not ln.startswith("#")]
    assert data and all(LINE_RE.match(ln) for ln in data)
    names = {re.match(r"[a-zA-Z_:][a-zA-Z0-9_:]*", ln).group(0) for ln in data}
    assert len([n for n in names if n.startswith("console_")]) >= 6
    assert "console_trino_up 1" in resp.text
