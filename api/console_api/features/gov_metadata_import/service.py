"""Parsing, planning, applying and exporting governance tags and contacts.

Writes go through the gov_tags service (resolved lazily from the registry), so manual values are protected
by gov_tags itself. Reads of the current state use gov_tags' documented service methods, except for the
bulk export, which reads the documented producer tables gov_tags_tags / gov_tags_contacts (read-only).
"""

from __future__ import annotations

import csv
import io
import logging
from dataclasses import dataclass, field
from typing import Any

import yaml

from console_api.core.sqlsafe import split_fqn

log = logging.getLogger("console.gov_metadata_import")

CONTACT_FIELDS = ("owner", "team", "oncall", "support_channel")
SENSITIVITIES = ("pii", "restricted", "internal", "public")
ROW_FIELDS = frozenset({"fqn", "tags", *CONTACT_FIELDS})
TAG_COLUMN_PREFIX = "tag."
ROW_LIST_KEYS = ("rows", "objects")
SOURCE = "imported"
BUNDLE_ACTOR = "bundle"


class ParseError(ValueError):
    """File-level problem: the whole upload is rejected (422)."""


class ServiceUnavailable(RuntimeError):
    """gov_tags is not registered (503)."""


def canonical_fqn(raw: Any) -> str:
    """Lowercase, unquoted, dot-joined 1-4 part name (same rule as core.sqlsafe.fqn)."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("fqn is required")
    try:
        parts = split_fqn(raw.strip())
    except ValueError as e:
        raise ValueError(f"invalid fqn: {raw!r}") from e
    if not 1 <= len(parts) <= 4 or any(not p or any(c.isspace() for c in p) for p in parts):
        raise ValueError(f"invalid fqn: {raw!r}")
    return ".".join(parts)


def resolve_format(fmt: str | None, filename: str | None) -> str:
    value = (fmt or "").strip().lower()
    if not value and filename and "." in filename:
        value = filename.rsplit(".", 1)[-1].lower()
    if value in ("yaml", "yml"):
        return "yaml"
    if value == "csv":
        return "csv"
    raise ParseError("unsupported format: use yaml or csv")


# ---------------------------------------------------------------- parsing


def _seq_lines(node: Any) -> list[int]:
    if isinstance(node, yaml.SequenceNode):
        return [c.start_mark.line + 1 for c in node.value]
    return []


def _child_seq_lines(root: Any, key: str) -> list[int]:
    if isinstance(root, yaml.MappingNode):
        for k, v in root.value:
            if isinstance(k, yaml.ScalarNode) and k.value == key:
                return _seq_lines(v)
    return []


def _expand_product(doc: dict[str, Any], lines: list[int]) -> list[tuple[int, Any]]:
    """Data-product YAML: owner/team (and optional oncall, support_channel, tags) apply to each table."""
    tables = doc.get("tables")
    if not isinstance(tables, list):
        raise ParseError("data product: tables must be a list")
    doc_tags = doc.get("tags") if isinstance(doc.get("tags"), dict) else {}
    out: list[tuple[int, Any]] = []
    for i, entry in enumerate(tables):
        line = lines[i] if i < len(lines) else 1
        if isinstance(entry, str):
            entry = {"fqn": entry}
        if not isinstance(entry, dict):
            out.append((line, entry))
            continue
        row = dict(entry)
        for f in CONTACT_FIELDS:
            if row.get(f) is None and doc.get(f) is not None:
                row[f] = doc.get(f)
        entry_tags = entry.get("tags")
        if isinstance(entry_tags, dict) or entry_tags is None:
            row["tags"] = {**doc_tags, **(entry_tags or {})}
        out.append((line, row))
    return out


def _parse_yaml(data: bytes) -> list[tuple[int, Any]]:
    text = _decode(data)
    try:
        doc = yaml.safe_load(text)
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as e:
        raise ParseError(f"invalid YAML: {e}") from e
    if doc is None:
        raise ParseError("empty file")
    if isinstance(doc, list):
        lines = _seq_lines(root)
        return [(lines[i] if i < len(lines) else 1, item) for i, item in enumerate(doc)]
    if isinstance(doc, dict):
        if "tables" in doc:
            return _expand_product(doc, _child_seq_lines(root, "tables"))
        for key in ROW_LIST_KEYS:
            if key in doc:
                if not isinstance(doc[key], list):
                    raise ParseError(f"{key} must be a list")
                lines = _child_seq_lines(root, key)
                return [(lines[i] if i < len(lines) else 1, item) for i, item in enumerate(doc[key])]
        if "fqn" in doc:
            return [(root.start_mark.line + 1 if root is not None else 1, doc)]
    raise ParseError("expected a list of rows, {rows: [...]} or a data-product document with tables[]")


def _parse_csv(data: bytes) -> list[tuple[int, Any]]:
    reader = csv.DictReader(io.StringIO(_decode(data)))
    header = [(h or "").strip() for h in (reader.fieldnames or [])]
    if "fqn" not in header:
        raise ParseError("CSV needs a header row with an fqn column")
    if "tags" in header:
        raise ParseError("CSV has no 'tags' column; use one tag.<key> column per tag (for example tag.domain)")
    unknown = [h for h in header if h not in ROW_FIELDS and not h.startswith(TAG_COLUMN_PREFIX)]
    if unknown:
        raise ParseError(f"unknown CSV column(s): {', '.join(unknown)}")
    rows: list[tuple[int, Any]] = []
    for raw_record in reader:
        line = reader.line_num
        if None in raw_record:  # more cells than header columns
            rows.append((line, {"__extra__": True}))
            continue
        record = {k.strip(): ("" if v is None else v) for k, v in raw_record.items()}
        if not any(str(v).strip() for v in record.values()):
            continue  # blank line
        row: dict[str, Any] = {}
        tags: dict[str, Any] = {}
        for col, val in record.items():
            if col.startswith(TAG_COLUMN_PREFIX):
                tags[col[len(TAG_COLUMN_PREFIX) :]] = val
            else:
                row[col] = val
        row["tags"] = tags
        rows.append((line, row))
    return rows


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise ParseError("file must be UTF-8 encoded") from e


def parse_document(fmt: str, data: bytes) -> list[tuple[int, Any]]:
    """Candidate rows as (line, raw) pairs. Raises ParseError for file-level problems only."""
    if fmt == "yaml":
        return _parse_yaml(data)
    if fmt == "csv":
        return _parse_csv(data)
    raise ParseError(f"unsupported format {fmt!r}")


def normalize_row(raw: Any) -> tuple[dict[str, Any] | None, str | None]:
    """Validate one candidate row. Returns (row, None) or (None, message). Empty values mean 'not provided'."""
    if not isinstance(raw, dict):
        return None, "row must be a mapping with an fqn"
    if raw.get("__extra__"):
        return None, "row has more values than the header"
    unknown = sorted(str(k) for k in raw if k not in ROW_FIELDS)
    if unknown:
        return None, f"unknown field(s): {', '.join(unknown)}"
    try:
        fqn = canonical_fqn(raw.get("fqn"))
    except ValueError as e:
        return None, str(e)
    out: dict[str, Any] = {"fqn": fqn}
    for f in CONTACT_FIELDS:
        v = raw.get(f)
        if v is None or (isinstance(v, str) and not v.strip()):
            out[f] = None
        elif isinstance(v, (dict, list)):
            return None, f"{f} must be a single value"
        else:
            out[f] = str(v).strip()
    tags_raw = raw.get("tags") or {}
    if not isinstance(tags_raw, dict):
        return None, "tags must be a mapping of key to value"
    tags: dict[str, str] = {}
    for k, v in tags_raw.items():
        key = str(k).strip()
        if not key:
            return None, "tag key is required"
        if isinstance(v, (dict, list)):
            return None, f"tag {key} must be a single value"
        val = "" if v is None else str(v).strip()
        if val == "":
            continue  # empty cell: leave the tag alone
        if key == "sensitivity" and val not in SENSITIVITIES:
            return None, f"sensitivity must be one of {', '.join(SENSITIVITIES)}"
        tags[key] = val
    out["tags"] = tags
    return out, None


# ---------------------------------------------------------------- planning


@dataclass
class RowPlan:
    fqn: str
    existed: bool
    contact_changes: dict[str, str] = field(default_factory=dict)
    tag_changes: dict[str, str] = field(default_factory=dict)
    protected: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.contact_changes or self.tag_changes)

    @property
    def outcome(self) -> str:
        if not self.changed:
            return "skipped"
        return "updated" if self.existed else "created"

    def to_dict(self, line: int) -> dict[str, Any]:
        return {
            "line": line,
            "fqn": self.fqn,
            "outcome": self.outcome,
            "changes": {"contacts": self.contact_changes, "tags": self.tag_changes},
            "protected": self.protected,
        }


def gov_tags_service(ctx: Any) -> Any:
    svc = ctx.registry.service("gov_tags")
    if svc is None:
        raise ServiceUnavailable("gov_tags is not available")
    return svc


async def plan_row(svc: Any, row: dict[str, Any], *, overwrite: bool) -> RowPlan:
    """Diff one normalized row against current state. Manual values are protected unless overwrite is set."""
    fqn = row["fqn"]
    cur_contacts = await svc.get_contacts(fqn)
    cur_tags = await svc.get_tags(fqn)
    existed = cur_contacts.get("source") is not None or bool(cur_tags)
    plan = RowPlan(fqn=fqn, existed=existed)

    contacts_manual = cur_contacts.get("source") == "manual"
    for f in CONTACT_FIELDS:
        v = row.get(f)
        if v is None:
            continue
        cur = cur_contacts.get(f)
        if v == cur:
            continue
        if contacts_manual and cur not in (None, "") and not overwrite:
            plan.protected.append(f)
            continue
        plan.contact_changes[f] = v

    by_key = {t["key"]: t for t in cur_tags}
    for k, v in row["tags"].items():
        cur = by_key.get(k)
        if cur is not None and cur["value"] == v:
            continue
        if cur is not None and cur["source"] == "manual" and not overwrite:
            plan.protected.append(f"tag:{k}")
            continue
        plan.tag_changes[k] = v
    return plan


async def apply_plan(svc: Any, plan: RowPlan, *, actor: str, overwrite: bool) -> None:
    """Write a plan through gov_tags. Overwrite writes as manual so the admin's values are then protected."""
    source = "manual" if overwrite else SOURCE
    if plan.contact_changes:
        await svc.set_contacts(plan.fqn, dict(plan.contact_changes), source=source, actor=actor)
    for k, v in plan.tag_changes.items():
        await svc.set_tag(plan.fqn, k, v, source=source, actor=actor)


async def run_import(ctx: Any, data: bytes, *, fmt: str, dry_run: bool, overwrite: bool, actor: str) -> dict[str, Any]:
    """Import a document. A bad row is reported and skipped; it never aborts the import."""
    svc = gov_tags_service(ctx)
    candidates = parse_document(fmt, data)
    report: dict[str, Any] = {
        "dry_run": dry_run,
        "total": len(candidates),
        "created": 0,
        "updated": 0,
        "skipped": 0,
        "errors": [],
        "rows": [],
    }
    for line, raw in candidates:
        row, problem = normalize_row(raw)
        if row is None:
            report["errors"].append({"line": line, "message": problem})
            continue
        try:
            plan = await plan_row(svc, row, overwrite=overwrite)
            if plan.changed and not dry_run:
                await apply_plan(svc, plan, actor=actor, overwrite=overwrite)
        except Exception as e:  # noqa: BLE001 - one bad row must not abort the import
            log.warning("import row %s (%s) failed: %s", line, row["fqn"], e)
            report["errors"].append({"line": line, "message": str(e) or type(e).__name__})
            continue
        report[plan.outcome] += 1
        report["rows"].append(plan.to_dict(line))
    report["errors"].sort(key=lambda e: e["line"])
    return report


# ---------------------------------------------------------------- export


async def export_rows(ctx: Any, fqns: set[str] | None = None) -> list[dict[str, Any]]:
    """One row per object that has a contact or a tag, sorted by fqn (the import format)."""
    contacts = await ctx.db.fetch(
        "SELECT fqn, owner, team, oncall, support_channel FROM gov_tags_contacts ORDER BY fqn"
    )
    tags = await ctx.db.fetch("SELECT fqn, key, value FROM gov_tags_tags ORDER BY fqn, key")
    by_fqn: dict[str, dict[str, Any]] = {}
    for c in contacts:
        entry = {f: c.get(f) for f in CONTACT_FIELDS if c.get(f) not in (None, "")}
        by_fqn.setdefault(c["fqn"], {}).update(entry)
    for t in tags:
        by_fqn.setdefault(t["fqn"], {}).setdefault("tags", {})[t["key"]] = t["value"]
    out: list[dict[str, Any]] = []
    for fqn in sorted(by_fqn):
        if fqns is not None and fqn not in fqns:
            continue
        item = {"fqn": fqn, **by_fqn[fqn]}
        if not any(k in item for k in CONTACT_FIELDS) and not item.get("tags"):
            continue
        item.setdefault("tags", {})
        out.append(item)
    return out


def to_yaml(rows: list[dict[str, Any]]) -> str:
    return yaml.safe_dump(rows, sort_keys=True, allow_unicode=True, default_flow_style=False)


def to_csv(rows: list[dict[str, Any]]) -> str:
    tag_keys = sorted({k for r in rows for k in r.get("tags", {})})
    header = ["fqn", *CONTACT_FIELDS, *(TAG_COLUMN_PREFIX + k for k in tag_keys)]
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)
    for r in rows:
        tags = r.get("tags", {})
        writer.writerow([r["fqn"], *(r.get(f) or "" for f in CONTACT_FIELDS), *(tags.get(k, "") for k in tag_keys)])
    return buf.getvalue()
