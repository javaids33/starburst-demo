import importlib
import os
import sys
import tempfile

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

sys.path.insert(0, os.path.dirname(__file__))


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("SINK_DATA_DIR", tempfile.mkdtemp())
    import app as appmod
    appmod = importlib.reload(appmod)
    return TestClient(appmod.app), appmod


def test_post_and_list(client):
    c, _ = client
    assert c.post("/hook/test", json={"a": 1}).json()["ok"]
    c.post("/hook/other", content="plain text")
    items = c.get("/messages", params={"channel": "test"}).json()
    assert items["total"] == 1 and items["items"][0]["body"] == {"a": 1}
    assert c.get("/messages").json()["total"] == 2


def test_cap_and_delete(client):
    c, mod = client
    for i in range(mod.MAX_MESSAGES + 5):
        c.post("/hook/x", json={"i": i})
    assert c.get("/messages").json()["total"] == mod.MAX_MESSAGES
    assert c.delete("/messages").json()["deleted"] == mod.MAX_MESSAGES
    assert c.get("/messages").json()["total"] == 0


def test_persists_jsonl(client):
    c, mod = client
    c.post("/hook/p", json={"k": "v"})
    assert "\"k\": \"v\"" in mod.LOG_FILE.read_text()
