"""bundle_tools: checklist and diff over promotion bundles (admin only).

The offline CLI lives in scripts/tcbundle.py. This feature reads bundles through bundle_export's
public helpers (format.read and service.get_blob); it never writes.
"""

from __future__ import annotations

from console_api.core.feature import Feature

from .router import router

FEATURE = Feature(
    id="bundle_tools",
    title="Bundle checklist and diff",
    router=router,
    requires=["bundle_export"],
    optional=["bundle_import"],
)
