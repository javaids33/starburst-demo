"""catalog_as_code orchestration: export -> commit, history, diff, drift, download.

The repository lives in CONSOLE_CATALOG_GIT_DIR (default /data/catalog-git; falls back to the system temp dir when
that is not writable) and is a bare git repo written by gitstore.py. Mount a volume there to keep it across
container re-creation.
"""

from __future__ import annotations

import asyncio
import difflib
import io
import json
import os
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from . import snapshot as snap
from .gitstore import Commit, GitRepo, NoSuchRef, blob_sha

DEFAULT_DIR = "/data/catalog-git"
DEFAULT_CATALOG = "iceberg"
MAX_DIFF_LINES = 600
LIVE = "live"
_LIVE_TTL_S = 20.0

_repos: dict[str, GitRepo] = {}
_locks: dict[int, asyncio.Lock] = {}
_live_cache: dict[tuple[str, ...], tuple[float, dict[str, bytes], list[str]]] = {}


class ExportError(Exception):
    """User-facing failure (HTTP 422)."""


class NotFound(Exception):
    pass


def _lock() -> asyncio.Lock:
    return _locks.setdefault(id(asyncio.get_running_loop()), asyncio.Lock())


def repo_dir() -> Path:
    return Path(os.environ.get("CONSOLE_CATALOG_GIT_DIR") or DEFAULT_DIR)


def _open_repo() -> GitRepo:
    path = repo_dir()
    try:
        repo = _repos.get(str(path)) or GitRepo(path)
        repo.init()
    except OSError:
        path = Path(tempfile.gettempdir()) / "catalog-git"
        repo = _repos.get(str(path)) or GitRepo(path)
        repo.init()
    _repos[str(repo.path)] = repo
    return repo


async def repo() -> GitRepo:
    return await asyncio.to_thread(_open_repo)


# ---------------------------------------------------------------- path helpers
def describe(path: str) -> dict[str, str]:
    """{'name': fqn, 'kind': table|view|mv|schema|catalog} from a tree path."""
    parts = path.split("/")
    leaf = parts[-1]
    if len(parts) == 2 and leaf == "_catalog.json":
        return {"name": parts[0], "kind": "catalog"}
    if len(parts) == 3 and leaf == "_schema.json":
        return {"name": f"{parts[0]}.{parts[1]}", "kind": "schema"}
    if len(parts) == 3 and leaf.endswith(".json") and leaf.count(".") >= 2:
        stem, kind, _ = leaf.rsplit(".", 2)
        return {"name": f"{parts[0]}.{parts[1]}.{stem}", "kind": kind}
    return {"name": path, "kind": "file"}


def _covered_of(r: GitRepo, files: dict[str, str]) -> list[str]:
    sha = files.get(snap.MANIFEST)
    if not sha:
        return []
    try:
        return list(json.loads(r.blob(sha)).get("covered") or [])
    except (ValueError, NoSuchRef):
        return []


def _commit_files(r: GitRepo, sha: str) -> tuple[Commit, dict[str, str]]:
    c = r.read_commit(sha)
    return c, r.read_tree(c.tree)


# ---------------------------------------------------------------- live snapshot (cached briefly)
async def live(ctx: Any, covered: list[str], fresh: bool = False) -> tuple[dict[str, bytes], list[str]]:
    key = tuple(covered)
    hit = _live_cache.get(key)
    if hit and not fresh and time.monotonic() - hit[0] < _LIVE_TTL_S:
        return hit[1], hit[2]
    files, warnings = await snap.build_snapshot(ctx, snap.scope_from_covered(covered), lenient=True)
    _live_cache[key] = (time.monotonic(), files, warnings)
    return files, warnings


# ---------------------------------------------------------------- diff
def _flat(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


def _changed_fields(a: str, b: str) -> list[str]:
    ja, jb = _flat(a), _flat(b)
    if not isinstance(ja, dict) or not isinstance(jb, dict):
        return []
    return sorted(k for k in set(ja) | set(jb) if ja.get(k) != jb.get(k))


def _item(path: str, change: str, old: str, new: str, with_diff: bool) -> dict[str, Any]:
    lines = list(
        difflib.unified_diff(
            old.splitlines(), new.splitlines(), fromfile=f"a/{path}", tofile=f"b/{path}", lineterm="", n=3
        )
    )
    adds = sum(1 for x in lines if x.startswith("+") and not x.startswith("+++"))
    dels = sum(1 for x in lines if x.startswith("-") and not x.startswith("---"))
    item: dict[str, Any] = {
        "path": path, "change": change, **describe(path),
        "fields": _changed_fields(old, new) if change == "changed" else [],
        "additions": adds, "deletions": dels,
    }
    if with_diff:
        item["truncated"] = len(lines) > MAX_DIFF_LINES
        item["diff"] = "\n".join(lines[:MAX_DIFF_LINES]) + "\n"
        item["old"] = old
        item["new"] = new
    return item


def compare(
    a: dict[str, str], b: dict[str, str], get_a: Any, get_b: Any, with_diff: bool = True
) -> list[dict[str, Any]]:
    """a/b: {path: blob sha}; get_a/get_b: path -> text. Manifest excluded."""
    out: list[dict[str, Any]] = []
    for path in sorted((set(a) | set(b)) - {snap.MANIFEST}):
        if path not in a:
            out.append(_item(path, "added", "", get_b(path), with_diff))
        elif path not in b:
            out.append(_item(path, "removed", get_a(path), "", with_diff))
        elif a[path] != b[path]:
            out.append(_item(path, "changed", get_a(path), get_b(path), with_diff))
    return out


def summarize(items: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "added": sum(1 for i in items if i["change"] == "added"),
        "removed": sum(1 for i in items if i["change"] == "removed"),
        "changed": sum(1 for i in items if i["change"] == "changed"),
        "total": len(items),
    }


async def _side(
    ctx: Any, r: GitRepo, ref: str, covered_hint: list[str] | None
) -> tuple[dict[str, str], Any, list[str], str]:
    """(path->sha, path->text, covered, resolved ref)."""
    if ref == LIVE:
        covered = covered_hint or []
        if not covered:
            raise ExportError("nothing to compare with live: export the catalog first")
        files, _ = await live(ctx, covered)
        shas = {p: blob_sha(b) for p, b in files.items()}
        return shas, (lambda p: files[p].decode("utf-8")), covered, LIVE
    try:
        sha = await asyncio.to_thread(r.resolve, ref)
    except NoSuchRef as e:
        raise NotFound(str(e)) from e
    _, tree = await asyncio.to_thread(_commit_files, r, sha)
    return tree, (lambda p: r.blob(tree[p]).decode("utf-8")), _covered_of(r, tree), sha


async def diff(ctx: Any, frm: str, to: str, with_diff: bool = True) -> dict[str, Any]:
    r = await repo()
    if frm == LIVE:
        raise ExportError("'from' must be a commit; use to=live for the live catalog")
    a, get_a, cov_a, sha_a = await _side(ctx, r, frm, None)
    b, get_b, cov_b, sha_b = await _side(ctx, r, to, cov_a)
    items = await asyncio.to_thread(compare, a, b, get_a, get_b, with_diff)
    return {"from": sha_a, "to": sha_b, "summary": summarize(items), "items": items, "covered": cov_b}


async def drift(ctx: Any, fresh: bool = False) -> dict[str, Any]:
    r = await repo()
    head = await asyncio.to_thread(r.head)
    if head is None:
        return {"has_baseline": False, "drifted": False, "head": None, "summary": summarize([]), "items": []}
    c, tree = await asyncio.to_thread(_commit_files, r, head)
    covered = _covered_of(r, tree)
    files, warnings = await live(ctx, covered, fresh=fresh)
    shas = {p: blob_sha(b) for p, b in files.items()}
    items = await asyncio.to_thread(
        compare, tree, shas, lambda p: r.blob(tree[p]).decode(), lambda p: files[p].decode(), False
    )
    return {
        "has_baseline": True, "drifted": bool(items), "head": head, "head_message": c.message.split("\n")[0],
        "head_time": c.ts, "covered": covered, "summary": summarize(items), "items": items, "warnings": warnings,
    }


# ---------------------------------------------------------------- export / history
def _commit_row(c: Commit, stats: dict[str, int] | None) -> dict[str, Any]:
    return {
        "sha": c.sha, "short": c.sha[:8], "author": c.author, "time": c.ts, "message": c.message,
        "parents": list(c.parents), **({"stats": stats} if stats is not None else {}),
    }


def _stats(a: dict[str, str], b: dict[str, str]) -> dict[str, int]:
    keys = (set(a) | set(b)) - {snap.MANIFEST}
    return {
        "added": sum(1 for k in keys if k not in a),
        "removed": sum(1 for k in keys if k not in b),
        "changed": sum(1 for k in keys if k in a and k in b and a[k] != b[k]),
        "files": sum(1 for k in b if k != snap.MANIFEST),
    }


async def export(ctx: Any, scope_raw: dict[str, Any] | None, message: str | None, actor: str) -> dict[str, Any]:
    try:
        scope = snap.normalize_scope(scope_raw)
    except snap.SnapshotError as e:
        raise ExportError(str(e)) from e
    if not scope["catalogs"] and not scope["schemas"]:
        scope["catalogs"] = [DEFAULT_CATALOG]
    try:
        files, warnings = await snap.build_snapshot(ctx, scope)
    except snap.SnapshotError as e:
        raise ExportError(str(e)) from e
    if not files:
        raise ExportError("selected scope has no schemas or objects to export")
    r = await repo()
    async with _lock():
        out = await asyncio.to_thread(_commit, r, scope, files, message, actor)
    _live_cache.clear()
    out["warnings"] = warnings
    return out


def _commit(
    r: GitRepo, scope: dict[str, list[str]], files: dict[str, bytes], message: str | None, actor: str
) -> dict[str, Any]:
    head = r.head()
    prev: dict[str, str] = {}
    if head:
        prev = r.read_tree(r.read_commit(head).tree)
    covered = snap.merge_covered(_covered_of(r, prev), scope)
    prefixes = tuple(snap.path_prefixes(scope))
    new = {p: sha for p, sha in prev.items() if p != snap.MANIFEST and not p.startswith(prefixes)}
    new.update({p: r.put_blob(b) for p, b in files.items()})
    new[snap.MANIFEST] = r.put_blob(snap.manifest_bytes(covered))
    tree = r.write_tree(new)
    if head and r.read_commit(head).tree == tree:
        return {"sha": head, "short": head[:8], "committed": False, "stats": _stats(prev, new), "covered": covered}
    stats = _stats(prev, new)
    text = (message or "").strip() or _default_message(scope, stats)
    sha = r.commit(tree, [head] if head else [], actor or "unknown", text, int(time.time()))
    r.set_head(sha)
    return {"sha": sha, "short": sha[:8], "committed": True, "stats": stats, "covered": covered}


def _default_message(scope: dict[str, list[str]], stats: dict[str, int]) -> str:
    what = ", ".join(snap.covered_list(scope))
    return f"Export {what}: {stats['added']} added, {stats['changed']} changed, {stats['removed']} removed"


async def history(limit: int = 50) -> dict[str, Any]:
    r = await repo()

    def run() -> list[dict[str, Any]]:
        commits = r.log(limit)
        rows = []
        for c in commits:
            tree = r.read_tree(c.tree)
            ptree = r.read_tree(r.read_commit(c.parents[0]).tree) if c.parents else {}
            rows.append(_commit_row(c, _stats(ptree, tree)))
        return rows

    rows = await asyncio.to_thread(run)
    return {"items": rows, "total": len(rows), "repo": str(r.path)}


async def files(ref: str) -> dict[str, Any]:
    r = await repo()
    try:
        sha = await asyncio.to_thread(r.resolve, ref)
    except NoSuchRef as e:
        raise NotFound(str(e)) from e
    _, tree = await asyncio.to_thread(_commit_files, r, sha)
    items = [{"path": p, **describe(p)} for p in sorted(tree) if p != snap.MANIFEST]
    return {"ref": sha, "items": items, "total": len(items), "covered": _covered_of(r, tree)}


async def file_content(ref: str, path: str) -> str:
    r = await repo()
    try:
        sha = await asyncio.to_thread(r.resolve, ref)
        _, tree = await asyncio.to_thread(_commit_files, r, sha)
        return r.blob(tree[path]).decode("utf-8")
    except (NoSuchRef, KeyError) as e:
        raise NotFound(path) from e


async def download(ref: str) -> tuple[bytes, Commit]:
    r = await repo()
    try:
        sha = await asyncio.to_thread(r.resolve, ref)
    except NoSuchRef as e:
        raise NotFound(str(e)) from e

    def run() -> tuple[bytes, Commit]:
        c, tree = _commit_files(r, sha)
        buf = io.BytesIO()
        t = time.gmtime(c.ts)
        stamp = (max(t.tm_year, 1980), t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec)
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(tree):
                zi = zipfile.ZipInfo(p, stamp)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.external_attr = 0o644 << 16
                z.writestr(zi, r.blob(tree[p]))
        return buf.getvalue(), c

    return await asyncio.to_thread(run)
