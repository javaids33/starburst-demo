"""auth: local users, login, session cookie and roles (opt-in via CONSOLE_AUTH_MODE=session).

Registers authn 'session' (cookie 'console_session' -> user). Trino queries still run with X-Trino-User set to the
authenticated user; Trino itself has no authentication on the dev stack.
"""

from __future__ import annotations

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .service import AuthService


async def startup(ctx) -> None:
    svc = AuthService(ctx)
    ctx.registry.register("authn", "session", svc.resolve)
    try:
        await svc.bootstrap()
    except Exception:
        ctx.log.exception("auth: bootstrap failed")


FEATURE = Feature(
    id="auth",
    title="Authentication",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    on_startup=startup,
)
