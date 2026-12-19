"""catalogs_admin: dynamic catalog management (versioned definitions, secrets, drop+create with rollback, reconcile).

Registers service 'catalogs_admin' and bundle provider 'catalogs' (order 10) in on_startup.
"""

from __future__ import annotations

from pathlib import Path

from starkey_api.core.feature import Feature

from .bundle import CatalogsBundleProvider
from .router import router
from .service import CatalogsAdminService
from .worker import run


async def startup(ctx) -> None:
    ctx.registry.register("service", "catalogs_admin", CatalogsAdminService(ctx))
    ctx.registry.register("bundle_provider", "catalogs", CatalogsBundleProvider())


FEATURE = Feature(
    id="catalogs_admin",
    title="Catalogs",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=startup,
)
