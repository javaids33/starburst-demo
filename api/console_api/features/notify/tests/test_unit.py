"""Pure-logic and delivery unit tests (httpx and SMTP mocked)."""

import hashlib
import hmac
import json
from email.message import EmailMessage

import httpx
import pytest

from console_api.features.notify import delivery, routing
from console_api.features.notify.routing import NotifyInvalid, route_matches
from console_api.features.notify.service import mask_config


def test_route_matches_kinds_and_severity():
    m = {"kinds": ["run_failed"], "severity_min": "warning"}
    assert route_matches(m, kind="run_failed", severity="critical", fqn=None, tags=None)[0]
    assert not route_matches(m, kind="write_failed", severity="critical", fqn=None, tags=None)[0]
    assert not route_matches(m, kind="run_failed", severity="info", fqn=None, tags=None)[0]
    assert route_matches({}, kind="x", severity="info", fqn=None, tags=None)[0]


def test_route_matches_fqn_prefix_respects_dot_boundary():
    m = {"fqn_prefix": "iceberg.demo"}
    assert route_matches(m, kind="k", severity="info", fqn="iceberg.demo.t", tags=None)[0]
    assert route_matches(m, kind="k", severity="info", fqn="iceberg.demo", tags=None)[0]
    assert not route_matches(m, kind="k", severity="info", fqn="iceberg.demo2.t", tags=None)[0]
    assert not route_matches(m, kind="k", severity="info", fqn=None, tags=None)[0]


def test_route_matches_tags():
    m = {"tag_key": "tier", "tag_value": "gold"}
    assert route_matches(m, kind="k", severity="info", fqn="a.b", tags={"tier": "gold"})[0]
    assert not route_matches(m, kind="k", severity="info", fqn="a.b", tags={"tier": "bronze"})[0]
    assert not route_matches(m, kind="k", severity="info", fqn="a.b", tags={})[0]
    assert route_matches({"tag_key": "tier"}, kind="k", severity="info", fqn="a.b", tags={"tier": "x"})[0]


def test_validate_channel_rules():
    assert routing.validate_channel("inapp", None, []) == {}
    with pytest.raises(NotifyInvalid):
        routing.validate_channel("webhook", {}, [])
    with pytest.raises(NotifyInvalid):
        routing.validate_channel("webhook", {"url": "http://evil.example.com/x"}, ["*.corp.local"])
    assert routing.validate_channel("webhook", {"url": "http://hooks.corp.local/x"}, ["*.corp.local"])
    assert routing.validate_channel("slack", {"url_env": "SLACK_URL"}, ["*.corp.local"])  # env urls checked at send
    with pytest.raises(NotifyInvalid):
        routing.validate_channel("sms", {}, [])
    with pytest.raises(NotifyInvalid):
        routing.validate_match({"bogus": 1})
    with pytest.raises(NotifyInvalid):
        routing.validate_match({"severity_min": "fatal"})


def test_mask_config_hides_url():
    assert mask_config({"url": "http://secret", "recipients": ["a"]}) == {"url": "***", "recipients": ["a"]}


def test_backoff_is_exponential_and_capped():
    assert [delivery.backoff_seconds(n) for n in (1, 2, 3, 4)] == [5, 10, 20, 40]
    assert delivery.backoff_seconds(30) == 900


def test_clean_error_strips_urls():
    err = delivery.clean_error(RuntimeError("boom at https://hooks.slack.com/services/T0/B0/SECRET failed"))
    assert "SECRET" not in err and "<url>" in err


async def test_webhook_posts_signed_json():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"], seen["sig"] = request.content, request.headers.get(delivery.SIGNATURE_HEADER)
        return httpx.Response(200)

    payload = {"kind": "run_failed", "title": "t", "body": "b", "severity": "critical", "fqn": "a.b.c", "link": None}
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await delivery.send_http(
            "webhook", payload, {"url": "http://sink/hook/x"}, secret="k", allowlist=[], client=client
        )
    assert json.loads(seen["body"]) == payload
    assert seen["sig"] == "sha256=" + hmac.new(b"k", seen["body"], hashlib.sha256).hexdigest()


async def test_slack_payload_has_text_and_blocks():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await delivery.send_http(
            "slack",
            {"kind": "k", "title": "T", "body": "B", "severity": "warning", "fqn": "a.b", "link": "/x"},
            {"url": "http://slack/hook"},
            secret="k",
            allowlist=[],
            client=client,
        )
    assert "T" in seen["text"] and seen["blocks"][0]["type"] == "section"


async def test_http_failure_and_missing_env_raise():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))) as client:
        with pytest.raises(delivery.DeliveryError, match="HTTP 500"):
            await delivery.send_http("webhook", {}, {"url": "http://x/y"}, secret="k", allowlist=[], client=client)
    with pytest.raises(delivery.DeliveryError, match="not set"):
        delivery.resolve_url({"url_env": "CONSOLE_NOTIFY_TEST_UNSET_VAR"}, [])
    with pytest.raises(delivery.DeliveryError, match="allowlist"):
        delivery.resolve_url({"url": "http://evil.example.com/x"}, ["*.corp.local"])


async def test_email_sent_through_smtp(monkeypatch):
    import aiosmtplib

    sent = {}

    async def fake_send(msg: EmailMessage, **kw):
        sent["msg"], sent["kw"] = msg, kw

    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    await delivery.send_email(
        {"title": "Boom", "body": "x", "severity": "critical", "kind": "k", "fqn": "a.b"},
        ["ops@example.com"],
        host="mailpit",
        port=1025,
    )
    assert sent["msg"]["To"] == "ops@example.com" and "Boom" in sent["msg"]["Subject"]
    assert sent["kw"]["hostname"] == "mailpit" and sent["kw"]["port"] == 1025
    with pytest.raises(delivery.DeliveryError):
        await delivery.send_email({}, [], host="h", port=1)


# ------------------------------------------------------------------ escalation target and ignored-contact warnings
class _FakeDb:
    def __init__(self, routes, channels):
        self.routes, self.channels = routes, channels

    async def fetch(self, sql, *args):
        if "notify_routes" in sql:
            return self.routes
        if "team = %s" in sql:
            return [c for c in self.channels if c["team"] == args[0] and c["enabled"]]
        return []

    async def fetchrow(self, sql, *args):
        if "name = %s" in sql:
            return next((c for c in self.channels if c["name"] == args[0] and c["enabled"]), None)
        if "type = 'email'" in sql:
            return next((c for c in self.channels if c["type"] == "email"), None)
        return None


class _Gov:
    def __init__(self, contacts):
        self.contacts = contacts

    async def effective_contacts(self, fqn):
        return {k: {"value": v} for k, v in self.contacts.items()}


def _svc(target, contacts):
    from types import SimpleNamespace

    from console_api.features.notify.service import NotifyService

    chans = [
        {"id": 1, "name": "team:finance", "team": "finance", "type": "inapp", "config": {}, "enabled": True},
        {"id": 2, "name": "fin-hook", "team": "finance", "type": "webhook", "config": {}, "enabled": True},
        {
            "id": 3,
            "name": "fin-email",
            "team": "finance",
            "type": "email",
            "config": {"recipients": ["fin@x.io"]},
            "enabled": True,
        },
        {"id": 4, "name": "support-hook", "team": None, "type": "webhook", "config": {}, "enabled": True},
    ]
    route = {
        "id": 9,
        "priority": 1,
        "match": {},
        "target": target,
        "channel_id": None,
        "throttle_minutes": 30,
        "enabled": True,
    }
    ctx = SimpleNamespace(
        db=_FakeDb([route], chans),
        registry=SimpleNamespace(service=lambda n: _Gov(contacts) if n == "gov_tags" else None),
    )
    return NotifyService(ctx)


async def test_escalation_prefers_oncall_over_team():
    tr = await _svc("escalation", {"oncall": "gina", "support_channel": "support-hook", "team": "finance"}).resolve(
        "a.b.c", "k", "warning"
    )
    assert [(d["channel"], d["recipient"]) for d in tr["deliveries"]] == [(None, "gina")]
    assert tr["warnings"] == []


async def test_escalation_falls_back_support_then_team():
    tr = await _svc("escalation", {"support_channel": "support-hook", "team": "finance"}).resolve("a.b.c", "k")
    assert [d["channel"] for d in tr["deliveries"]] == ["support-hook"]
    tr = await _svc("escalation", {"team": "finance"}).resolve("a.b.c", "k")
    assert [d["channel"] for d in tr["deliveries"]] == ["fin-hook", "fin-email", "team:finance"]
    assert tr["deliveries"][1]["display_recipient"] == "fin@x.io"


async def test_team_route_warns_when_it_ignores_populated_contacts():
    tr = await _svc("team", {"oncall": "gina", "support_channel": "support-hook", "team": "finance"}).resolve(
        "a.b.c", "k"
    )
    assert len(tr["warnings"]) == 1
    assert "oncall=gina" in tr["warnings"][0] and "escalation" in tr["warnings"][0]
    assert (await _svc("team", {"team": "finance"}).resolve("a.b.c", "k"))["warnings"] == []
    assert routing.validate_match({}) == {} and "escalation" in routing.TARGETS
