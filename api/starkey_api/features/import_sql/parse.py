"""Pure SQL-file analysis for import_sql: statement splitting, reads/writes, and edge inference (no I/O)."""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any

from sqlglot import exp, parse
from sqlglot.errors import SqlglotError

DIALECT = "trino"
MAX_FILES = 500
MAX_ZIP_BYTES = 20 * 1024 * 1024
MAX_STATEMENTS = 100  # jobs_api limit per job
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,127}$")
_DEPENDS_RE = re.compile(r"^\s*--\s*depends_on\s*:\s*(.+?)\s*$", re.I | re.M)


class ImportError_(ValueError):
    """Bad upload (HTTP 422)."""


# ---------------------------------------------------------------- splitting


def split_statements(text: str) -> list[str]:
    """Split on top-level semicolons, honouring quotes and comments. Blank fragments are dropped."""
    out: list[str] = []
    buf: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        two = text[i:i + 2]
        if ch in ("'", '"'):
            j = i + 1
            while j < n:
                if text[j] == ch:
                    if j + 1 < n and text[j + 1] == ch:
                        j += 2
                        continue
                    break
                j += 1
            buf.append(text[i:j + 1])
            i = j + 1
        elif two == "--":
            j = text.find("\n", i)
            j = n if j < 0 else j
            buf.append(text[i:j])
            i = j
        elif two == "/*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            buf.append(text[i:j])
            i = j
        elif ch == ";":
            out.append("".join(buf))
            buf = []
            i += 1
        else:
            buf.append(ch)
            i += 1
    out.append("".join(buf))
    return [s.strip() for s in out if s.strip()]


# ---------------------------------------------------------------- reads / writes


@dataclass
class Stmt:
    sql: str
    writes: list[str] = field(default_factory=list)
    reads: list[str] = field(default_factory=list)
    parsed: bool = True
    empty: bool = False  # comments only


def _qualify(t: exp.Table, catalog: str | None, schema: str | None) -> str | None:
    name = t.name
    if not name or not isinstance(t.this, exp.Identifier):
        return None
    parts = [p for p in (t.catalog, t.db, name) if p]
    parts = [p.split("$", 1)[0].lower() for p in parts]
    if len(parts) == 1:
        if catalog and schema:
            parts = [catalog.lower(), schema.lower(), *parts]
    elif len(parts) == 2 and catalog:
        parts = [catalog.lower(), *parts]
    return ".".join(parts)


def _target(root: exp.Expression) -> exp.Table | None:
    node: Any = root.this
    if isinstance(node, exp.Schema):
        node = node.this
    return node if isinstance(node, exp.Table) else None


def analyze_statement(sql: str, catalog: str | None = None, schema: str | None = None) -> Stmt:
    """Reads/writes of one statement. Unparseable text yields parsed=False and no reads/writes."""
    try:
        trees = [t for t in parse(sql, read=DIALECT) if t is not None]
    except SqlglotError:
        return Stmt(sql=sql, parsed=False)
    if not trees:
        return Stmt(sql=sql, empty=True)
    if len(trees) != 1:
        return Stmt(sql=sql)
    root = trees[0]
    write: exp.Table | None = None
    if isinstance(root, (exp.Insert, exp.Merge)):
        write = _target(root)
    elif isinstance(root, exp.Create):
        kind = str(root.args.get("kind") or "").upper()
        if kind in ("TABLE", "VIEW", "MATERIALIZED VIEW"):
            write = _target(root)
    ctes = {c.alias.lower() for c in root.find_all(exp.CTE) if c.alias}
    reads: list[str] = []
    for t in root.find_all(exp.Table):
        if t is write:
            continue
        if not t.db and not t.catalog and t.name.lower() in ctes:
            continue
        q = _qualify(t, catalog, schema)
        if q and q not in reads:
            reads.append(q)
    writes = []
    if write is not None:
        w = _qualify(write, catalog, schema)
        if w:
            writes.append(w)
            reads = [r for r in reads if r != w] if isinstance(root, exp.Create) else reads
    return Stmt(sql=sql, writes=writes, reads=reads)


# ---------------------------------------------------------------- files -> proposal


def job_name_for(path: str) -> str:
    base = re.sub(r"\.sql$", "", path.strip("/"), flags=re.I)
    name = re.sub(r"[^a-z0-9]+", "_", base.lower()).strip("_") or "job"
    return name[:120]


def _resolve_ref(ref: str, paths: list[str]) -> str | None:
    ref = ref.strip().strip("'\"").replace("\\", "/")
    norm = posixpath.normpath(ref.lstrip("./")) if ref else ref
    for cand in (ref, norm):
        if cand in paths:
            return cand
    for p in paths:
        if p.endswith("/" + norm) or posixpath.splitext(p)[0] in (norm, ref):
            return p
    hits = [p for p in paths if posixpath.basename(p) in (norm, norm + ".sql")]
    return hits[0] if len(hits) == 1 else None


def _reaches(adj: dict[str, set[str]], src: str, dst: str) -> bool:
    seen, stack = set(), [src]
    while stack:
        cur = stack.pop()
        if cur == dst:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(adj.get(cur, ()))
    return False


def build_proposal(
    files: list[dict[str, str]], default_catalog: str | None = None, default_schema: str | None = None
) -> dict[str, Any]:
    """files: [{path, sql}] -> {jobs, edges, warnings}. Pure and deterministic."""
    warnings: list[str] = []
    files = sorted(files, key=lambda f: f["path"])
    jobs: list[dict[str, Any]] = []
    used: set[str] = set()
    parsed_by_path: dict[str, list[Stmt]] = {}
    for f in files:
        path, text = f["path"], f["sql"]
        stmts = [analyze_statement(s, default_catalog, default_schema) for s in split_statements(text)]
        stmts = [s for s in stmts if not s.empty]
        if not stmts:
            warnings.append(f"{path}: no statements found, skipped")
            continue
        if len(stmts) > MAX_STATEMENTS:
            warnings.append(f"{path}: {len(stmts)} statements exceeds the job limit of {MAX_STATEMENTS}, skipped")
            continue
        for i, s in enumerate(stmts, 1):
            if not s.parsed:
                warnings.append(f"{path}: statement {i} could not be parsed; imported verbatim")
        name = base = job_name_for(path)
        k = 2
        while name in used:
            name = f"{base}_{k}"
            k += 1
        used.add(name)
        parsed_by_path[path] = stmts
        writes = sorted({w for s in stmts for w in s.writes})
        reads = sorted({r for s in stmts for r in s.reads} - set(writes))
        jobs.append({
            "name": name, "path": path,
            "statements": [{"kind": "sql", "sql": s.sql} for s in stmts],
            "reads": reads, "writes": writes,
            "depends_on": [d.strip() for m in _DEPENDS_RE.finditer(text) for d in m.group(1).split(",") if d.strip()],
        })

    by_path = {j["path"]: j for j in jobs}
    paths = list(by_path)
    adj: dict[str, set[str]] = {j["name"]: set() for j in jobs}
    edges: list[dict[str, Any]] = []

    def add(a: str, b: str, source: str, via: list[str]) -> None:
        if b in adj[a]:
            return
        if a == b or _reaches(adj, b, a):
            warnings.append(f"dropped {source} edge {a} -> {b}: it would create a cycle")
            return
        adj[a].add(b)
        edges.append({"from": a, "to": b, "source": source, "via": via})

    for j in jobs:  # explicit header edges win over inferred ones
        for ref in j["depends_on"]:
            p = _resolve_ref(ref, paths)
            if p is None:
                warnings.append(f"{j['path']}: depends_on {ref!r} matches no imported file")
            else:
                add(by_path[p]["name"], j["name"], "header", [])
    writers: dict[str, list[dict[str, Any]]] = {}
    for j in jobs:
        for w in j["writes"]:
            writers.setdefault(w, []).append(j)
    for j in jobs:
        for r in j["reads"]:
            for a in writers.get(r, []):
                if a is not j:
                    add(a["name"], j["name"], "inferred", [r])
    for j in jobs:
        del j["depends_on"]
    return {"jobs": jobs, "edges": edges, "warnings": warnings}


# ---------------------------------------------------------------- upload handling


def files_from_zip(data: bytes) -> tuple[list[dict[str, str]], list[str]]:
    warnings: list[str] = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ImportError_("upload is not a valid zip file") from e
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if sum(i.file_size for i in infos) > MAX_ZIP_BYTES:
        raise ImportError_("zip is too large when uncompressed")
    files: list[dict[str, str]] = []
    for i in infos:
        path = normalize_path(i.filename)
        if path is None or path.startswith("__MACOSX/"):
            if path is None:
                warnings.append(f"{i.filename}: unsafe path skipped")
            continue
        if not path.lower().endswith(".sql"):
            continue
        files.append({"path": path, "sql": zf.read(i).decode("utf-8", errors="replace")})
    if len(files) > MAX_FILES:
        raise ImportError_(f"too many files (max {MAX_FILES})")
    return files, warnings


def normalize_path(p: str) -> str | None:
    p = p.replace("\\", "/")
    if p.startswith("/") or re.match(r"^[A-Za-z]:", p):
        return None
    n = posixpath.normpath(p)
    if n == ".." or n.startswith("../") or n == ".":
        return None
    return n


def clean_files(raw: Any) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        raise ImportError_("files must be a list of {path, sql}")
    if len(raw) > MAX_FILES:
        raise ImportError_(f"too many files (max {MAX_FILES})")
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for f in raw:
        if not isinstance(f, dict) or not isinstance(f.get("path"), str) or not isinstance(f.get("sql"), str):
            raise ImportError_("each file needs string fields path and sql")
        p = normalize_path(f["path"])
        if p is None:
            raise ImportError_(f"unsafe path: {f['path']!r}")
        if p in seen:
            raise ImportError_(f"duplicate path: {p!r}")
        seen.add(p)
        out.append({"path": p, "sql": f["sql"]})
    if not out:
        raise ImportError_("no SQL files supplied")
    return out
