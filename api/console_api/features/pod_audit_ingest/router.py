"""HTTP API: /api/v1/pod_audit_ingest/...

POST /batch                    Bearer pod token (401 when missing or unknown). Body {events: [...]} <= 5 MB (413 above).
                               -> {inserted}
GET  /summary?pod_id=...       per-pod usage over window_s (default 3600, 60..30 days): qps, p50/p95 duration,
                               engine split, error rate, top tables (sqlglot over sql_text when present).
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import ValidationError

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx

from .service import MAX_BATCH_BYTES, BatchIn, PodAuditService

router = APIRouter(tags=["pod_audit_ingest"])

MAX_WINDOW_S = 30 * 24 * 3600


def _bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


@router.post("/batch")
async def batch(
    request: Request,
    authorization: str | None = Header(default=None),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, int]:
    svc = PodAuditService(ctx)
    pod_id = await svc.pod_for_token(_bearer(authorization))
    if pod_id is None:
        raise HTTPException(401, "invalid or missing pod token", headers={"WWW-Authenticate": "Bearer"})
    raw = await request.body()
    if len(raw) > MAX_BATCH_BYTES:
        raise HTTPException(413, f"batch exceeds {MAX_BATCH_BYTES} bytes")
    try:
        body = BatchIn.model_validate_json(raw)
    except ValidationError:
        raise HTTPException(422, "invalid batch body") from None
    return {"inserted": await svc.ingest(pod_id, body.events)}


@router.get("/summary")
async def summary(
    pod_id: str,
    window_s: int = Query(default=3600, ge=60, le=MAX_WINDOW_S),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        uuid.UUID(pod_id)
    except ValueError:
        raise HTTPException(422, "pod_id must be a uuid") from None
    svc = PodAuditService(ctx)
    if not await svc.pod_exists(pod_id):
        raise HTTPException(404, "pod not found")
    return await svc.summary(pod_id, window_s)
