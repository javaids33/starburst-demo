"""Version-tolerant Arrow fetch for DuckDB results.

DuckDB 2.x removed ``fetch_arrow_table()`` in favour of ``to_arrow_table()`` (added in 1.4);
DuckDB 1.1-1.3 only have ``fetch_arrow_table()`` / ``arrow()``. pyproject pins ``duckdb>=1.1.0``,
so every call site goes through :func:`fetch_arrow` instead of picking one spelling.
Also works for :class:`starkey.sources.starburst.TrinoResult`, which mimics the cursor surface.
"""

from __future__ import annotations

from typing import Any

import pyarrow as pa

_METHODS = ("to_arrow_table", "fetch_arrow_table", "arrow")


def fetch_arrow(result: Any) -> pa.Table:
    """Materialise a DuckDB connection/relation result (or TrinoResult) as a ``pyarrow.Table``."""
    for name in _METHODS:
        fn = getattr(result, name, None)
        if callable(fn):
            out = fn()
            if isinstance(out, pa.RecordBatchReader):
                out = out.read_all()
            return out
    raise TypeError(f"{type(result).__name__} has no Arrow fetch method (tried {', '.join(_METHODS)})")
