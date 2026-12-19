# ruff: noqa: E501
"""Log-bucket histograms so percentiles survive hourly rollups (pure)."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable

# upper bucket edges in seconds; the last bucket is open-ended
EDGES = [0.001, 0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600]
N_BUCKETS = len(EDGES) + 1


def bucket_of(value: float) -> int:
    return min(bisect_left(EDGES, max(value, 0.0)), N_BUCKETS - 1)


def quantile(counts: dict[int, int], q: float) -> float | None:
    """q in 0..1 from {bucket: n}; linear interpolation inside the bucket."""
    total = sum(counts.values())
    if total <= 0:
        return None
    target = q * total
    seen = 0.0
    for b in range(N_BUCKETS):
        n = counts.get(b, 0)
        if n and seen + n >= target:
            lo = 0.0 if b == 0 else EDGES[b - 1]
            hi = EDGES[b] if b < len(EDGES) else EDGES[-1] * 2
            frac = (target - seen) / n
            return round(lo + (hi - lo) * min(max(frac, 0.0), 1.0), 6)
        seen += n
    return EDGES[-1]


def merge(rows: Iterable[tuple[int, int]]) -> dict[int, int]:
    out: dict[int, int] = {}
    for b, n in rows:
        out[int(b)] = out.get(int(b), 0) + int(n)
    return out
