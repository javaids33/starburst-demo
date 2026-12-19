"""sql_lint: validate and dry-run SQL through Trino without scanning data.

Per statement: EXPLAIN (TYPE VALIDATE) for errors, EXPLAIN (TYPE IO) for the tables read and written, and
sqlglot warnings for risky statements (DROP, TRUNCATE, DELETE/UPDATE without WHERE, writes to another catalog).
Owns no tables. Registers the `sql_lint` service (check, io) for other features.
"""

from console_api.core.context import Ctx
from console_api.core.feature import Feature

from .router import router
from .service import SqlLintService


async def startup(ctx: Ctx) -> None:
    ctx.registry.register("service", "sql_lint", SqlLintService(ctx))


FEATURE = Feature(
    id="sql_lint",
    title="SQL validation",
    router=router,
    on_startup=startup,
)
