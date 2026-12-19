"""dataset_heat: where traffic goes. Hot/warm/cool/cold/dormant rating per table, view and MV, and safe cleanup."""

from pathlib import Path

from console_api.core.feature import Feature

from .router import router
from .service import startup
from .worker import run

FEATURE = Feature(
    id="dataset_heat",
    title="Dataset heat",
    router=router,
    migrations_dir=Path(__file__).parent / "migrations",
    workers=[run],
    on_startup=startup,
    optional=["storage_growth", "lineage", "managed_mv", "import_dbt", "impact_analysis", "gov_tags", "notify",
              "cost_model", "freshness", "releases"],
)
