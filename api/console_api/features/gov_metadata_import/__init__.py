"""gov_metadata_import: bulk import/export of governance tags and contacts (YAML/CSV, data-product YAML).

Also registers the `gov_tags_export` bundle provider so tags travel in environment promotion bundles.
"""

from __future__ import annotations

from console_api.core.feature import Feature

from .bundle import GovTagsExportProvider
from .router import router


async def on_startup(ctx) -> None:  # noqa: ANN001
    ctx.registry.register("bundle_provider", "gov_tags_export", GovTagsExportProvider())


FEATURE = Feature(
    id="gov_metadata_import",
    title="Metadata import/export",
    router=router,
    on_startup=on_startup,
    requires=["gov_tags"],
)
