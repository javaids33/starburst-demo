"""Pure-logic and delivery unit tests (httpx and SMTP mocked)."""

import hashlib
import hmac
import json
from email.message import EmailMessage

import httpx
import pytest

from starkey_api.features.notify import delivery, routing
from starkey_api.features.notify.routing import NotifyInvalid, route_matches
from starkey_api.features.notify.service import mask_config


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
        delivery.resolve_url({"url_env": "STARKEY_NOTIFY_TEST_UNSET_VAR"}, [])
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
