"""sql_lint HTTP API (mounted at /api/v1/sql_lint)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from starkey_api.core.context import Ctx
from starkey_api.core.deps import current_user, get_ctx

from .service import SqlLintService

router = APIRouter()

MAX_STATEMENTS = 200
MAX_STATEMENT_CHARS = 200_000


class CheckIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    statements: list[str] = Field(min_length=1, max_length=MAX_STATEMENTS)
    catalog: str | None = Field(default=None, max_length=200)
    schema_name: str | None = Field(default=None, alias="schema", max_length=200)

    def statement_texts(self) -> list[str]:
        for s in self.statements:
            if len(s) > MAX_STATEMENT_CHARS:
                raise HTTPException(422, f"statement exceeds {MAX_STATEMENT_CHARS} characters")
        return self.statements


@router.post("/check")
async def check(body: CheckIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)) -> dict:
    if ctx.trino is None:
        raise HTTPException(503, "Trino is unavailable")
    svc = SqlLintService(ctx)
    return await svc.check(body.statement_texts(), catalog=body.catalog, schema=body.schema_name, user=str(user))
