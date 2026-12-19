"""Cluster overview: Trino version, nodes, live queries (with admin kill) and sampled history."""

from pathlib import Path

from starkey_api.core.feature import Feature

from .router import router
from .service import startup
from .worker import run

FEATURE = Feature(
    id="cluster_overview",
    title="Cluster overview",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=startup,
)
