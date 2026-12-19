"""Prometheus text exposition (format 0.0.4). Pure functions, no I/O."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

METRIC_NAME_RE = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
LABEL_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


@dataclass
class Family:
    """One metric family: a name, a TYPE (gauge|counter), HELP text and labelled samples."""

    name: str
    help: str
    type: str = "gauge"  # gauge | counter | summary
    samples: list[tuple[Mapping[str, str], float]] = field(default_factory=list)
    # Extra series appended to the family name, e.g. a summary's _sum and _count: (suffix, labels, value)
    parts: list[tuple[str, Mapping[str, str], float]] = field(default_factory=list)

    def add(self, value: float | int | None, **labels: str) -> None:
        """Append a sample. None (no data) is skipped so the scrape never carries a fake zero."""
        if value is None:
            return
        self.samples.append((labels, float(value)))

    def add_part(self, suffix: str, value: float | int | None, **labels: str) -> None:
        if value is None:
            return
        self.parts.append((suffix, labels, float(value)))


def _escape_help(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\n", "\\n")


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _format_value(value: float) -> str:
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    return repr(value)


def render(families: Iterable[Family]) -> str:
    """Render families as exposition text. Families without samples are still emitted (HELP/TYPE only)."""
    out: list[str] = []
    for fam in families:
        if not METRIC_NAME_RE.match(fam.name):
            raise ValueError(f"invalid metric name {fam.name!r}")
        if fam.type not in ("gauge", "counter", "summary"):
            raise ValueError(f"unsupported metric type {fam.type!r}")
        out.append(f"# HELP {fam.name} {_escape_help(fam.help)}")
        out.append(f"# TYPE {fam.name} {fam.type}")
        rows = [(fam.name, labels, value) for labels, value in fam.samples]
        rows += [(fam.name + suffix, labels, value) for suffix, labels, value in fam.parts]
        for name, labels, value in rows:
            for key in labels:
                if not LABEL_NAME_RE.match(key):
                    raise ValueError(f"invalid label name {key!r}")
            if labels:
                body = ",".join(f'{k}="{_escape_label(str(v))}"' for k, v in labels.items())
                out.append(f"{name}{{{body}}} {_format_value(value)}")
            else:
                out.append(f"{name} {_format_value(value)}")
    return "\n".join(out) + "\n"


def sample_count(families: Iterable[Family]) -> int:
    """Number of families that carry at least one sample (the 'metrics' a scrape actually exposes)."""
    return sum(1 for f in families if f.samples)
