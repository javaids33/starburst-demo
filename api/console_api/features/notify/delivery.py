"""Channel senders. `deliver()` returns None on success or raises DeliveryError; secrets never leak into errors."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from email.message import EmailMessage
from typing import Any

import httpx

from .routing import host_allowed

SIGNATURE_HEADER = "X-Console-Signature"
HTTP_TIMEOUT_S = 5.0
_URL_RE = re.compile(r"https?://\S+")


class DeliveryError(Exception):
    pass


def clean_error(exc: BaseException) -> str:
    """Short error text with URLs removed (they may embed tokens)."""
    msg = _URL_RE.sub("<url>", str(exc) or "")
    return f"{type(exc).__name__}: {msg}"[:500]


def resolve_url(config: dict[str, Any], allowlist: list[str]) -> str:
    url = config.get("url")
    if not url and config.get("url_env"):
        url = os.environ.get(str(config["url_env"]))
        if not url:
            raise DeliveryError(f"environment variable {config['url_env']} is not set")
    if not url:
        raise DeliveryError("channel has no url")
    if not host_allowed(str(url), allowlist):
        raise DeliveryError("url host is not in the webhook_allowlist")
    return str(url)


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _slack_blocks(payload: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    icon = {"critical": ":rotating_light:", "warning": ":warning:"}.get(payload.get("severity"), ":information_source:")
    text = f"{icon} *{payload.get('title', '')}*"
    blocks: list[dict[str, Any]] = [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]
    if payload.get("body"):
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": str(payload["body"])[:2900]}})
    ctx = [f"kind: {payload.get('kind')}", f"severity: {payload.get('severity')}"]
    if payload.get("fqn"):
        ctx.append(f"object: `{payload['fqn']}`")
    if payload.get("link"):
        ctx.append(f"<{payload['link']}|open>")
    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": " | ".join(ctx)}]})
    return text, blocks


async def send_http(
    kind: str,
    payload: dict[str, Any],
    config: dict[str, Any],
    *,
    secret: str,
    allowlist: list[str],
    client: httpx.AsyncClient | None = None,
) -> None:
    url = resolve_url(config, allowlist)
    if kind == "slack":
        text, blocks = _slack_blocks(payload)
        body_obj: dict[str, Any] = {"text": text, "blocks": blocks}
    else:
        body_obj = {k: payload.get(k) for k in ("kind", "title", "body", "severity", "fqn", "link")}
    body = json.dumps(body_obj, sort_keys=True).encode()
    headers = {"Content-Type": "application/json", SIGNATURE_HEADER: sign(secret, body)}
    own = client is None
    c = client or httpx.AsyncClient(timeout=HTTP_TIMEOUT_S)
    try:
        resp = await c.post(url, content=body, headers=headers)
    finally:
        if own:
            await c.aclose()
    if resp.status_code >= 300:
        raise DeliveryError(f"HTTP {resp.status_code}")


async def send_email(payload: dict[str, Any], recipients: list[str], *, host: str, port: int) -> None:
    if not recipients:
        raise DeliveryError("no email recipients")
    import aiosmtplib

    msg = EmailMessage()
    msg["From"] = "console@localhost"
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = f"[{payload.get('severity', 'info')}] {payload.get('title', '')}"
    lines = [str(payload.get("body") or "")]
    if payload.get("fqn"):
        lines.append(f"Object: {payload['fqn']}")
    if payload.get("link"):
        lines.append(f"Link: {payload['link']}")
    lines.append(f"Kind: {payload.get('kind')}")
    msg.set_content("\n".join(lines))
    await aiosmtplib.send(msg, hostname=host, port=port, start_tls=False, use_tls=False, timeout=10)


def backoff_seconds(attempts: int) -> int:
    """Delay before the next try after `attempts` failed tries: 5s, 10s, 20s, 40s ... capped at 15 minutes."""
    return min(5 * 2 ** max(attempts - 1, 0), 900)
