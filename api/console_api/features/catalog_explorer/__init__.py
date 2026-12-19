"""Catalog explorer API: tree, table detail, comments, maintenance and guarded DDL."""

from console_api.core.feature import Feature

from .router import router

FEATURE = Feature(id="catalog_explorer", title="Catalog explorer", router=router)
