"""Optional Marquez integration: status/link for the Marquez OpenLineage backend."""

from starkey_api.core.feature import Feature

from .router import router

FEATURE = Feature(id="marquez", title="Marquez lineage", router=router)
