"""A small real git repository, written in pure Python (no git binary needed in the API image).

The api image is python:3.12-slim, which ships without git, so exports are committed by writing git's own
on-disk format directly: loose zlib objects (blob, tree, commit), `HEAD` and `refs/heads/main`. The result is a
normal repository: `git log`, `git diff`, `git clone` and `git fsck` work on it. Reading handles loose objects and,
when a `git` binary happens to exist (for example after someone ran `git gc` on the volume), falls back to
`git cat-file` for objects that were packed.

Everything is synchronous; callers run it in a thread.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path

BRANCH = "main"
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_NAME_CLEAN = re.compile(r"[<>\n\r\x00]")


class GitError(Exception):
    pass


class NoSuchRef(GitError):
    pass


@dataclass(frozen=True)
class Commit:
    sha: str
    tree: str
    parents: tuple[str, ...]
    author: str
    email: str
    ts: int
    message: str


def blob_sha(data: bytes) -> str:
    """The id git would give `data` as a blob (nothing is written)."""
    return hashlib.sha1(f"blob {len(data)}".encode() + b"\0" + data).hexdigest()  # noqa: S324


def _clean_ident(v: str) -> str:
    return _NAME_CLEAN.sub("", v).strip() or "unknown"


class GitRepo:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._tree_cache: dict[str, dict[str, str]] = {}

    # ------------------------------------------------------------------ init
    def init(self) -> None:
        for d in ("objects", "refs/heads", "refs/tags"):
            (self.path / d).mkdir(parents=True, exist_ok=True)
        head = self.path / "HEAD"
        if not head.exists():
            head.write_text(f"ref: refs/heads/{BRANCH}\n")
        cfg = self.path / "config"
        if not cfg.exists():
            cfg.write_text("[core]\n\trepositoryformatversion = 0\n\tfilemode = false\n\tbare = true\n")

    @property
    def initialised(self) -> bool:
        return (self.path / "HEAD").exists() and (self.path / "objects").is_dir()

    # ------------------------------------------------------------------ objects
    def _obj_path(self, sha: str) -> Path:
        return self.path / "objects" / sha[:2] / sha[2:]

    def put(self, kind: str, data: bytes) -> str:
        raw = f"{kind} {len(data)}".encode() + b"\0" + data
        sha = hashlib.sha1(raw).hexdigest()  # noqa: S324 - git object ids are sha1
        p = self._obj_path(sha)
        if p.exists():
            return sha
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix="tmp_obj_")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(zlib.compress(raw, 1))
            os.replace(tmp, p)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return sha

    def get(self, sha: str) -> tuple[str, bytes]:
        p = self._obj_path(sha)
        if p.exists():
            raw = zlib.decompress(p.read_bytes())
            head, _, body = raw.partition(b"\0")
            return head.split(b" ", 1)[0].decode(), body
        git = shutil.which("git")
        if git:  # packed object (someone ran `git gc` on the volume)
            try:
                kind = subprocess.run(  # noqa: S603
                    [git, f"--git-dir={self.path}", "cat-file", "-t", sha], capture_output=True, check=True, timeout=30
                ).stdout.decode().strip()
                body = subprocess.run(  # noqa: S603
                    [git, f"--git-dir={self.path}", "cat-file", kind, sha], capture_output=True, check=True, timeout=30
                ).stdout
                return kind, body
            except (subprocess.SubprocessError, OSError):
                pass
        raise NoSuchRef(f"object {sha} not found")

    def put_blob(self, data: bytes) -> str:
        return self.put("blob", data)

    def blob(self, sha: str) -> bytes:
        kind, body = self.get(sha)
        if kind != "blob":
            raise GitError(f"{sha} is a {kind}, not a blob")
        return body

    # ------------------------------------------------------------------ trees
    def write_tree(self, snapshot: dict[str, str]) -> str:
        """snapshot: {'a/b/c.json': <blob sha>} -> root tree sha (nested trees are written)."""
        root: dict = {}
        for path, sha in snapshot.items():
            parts = path.split("/")
            node = root
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = sha

        def emit(node: dict) -> str:
            entries: list[tuple[bytes, bytes, bytes]] = []
            for name, val in node.items():
                nb = name.encode("utf-8")
                if isinstance(val, dict):
                    entries.append((nb + b"/", b"40000", bytes.fromhex(emit(val))))
                else:
                    entries.append((nb, b"100644", bytes.fromhex(val)))
            entries.sort(key=lambda e: e[0])  # git orders trees as if directory names ended in '/'
            body = b"".join(mode + b" " + key.rstrip(b"/") + b"\0" + sha for key, mode, sha in entries)
            return self.put("tree", body)

        return emit(root)

    def read_tree(self, tree_sha: str) -> dict[str, str]:
        """Flatten a tree into {path: blob sha}."""
        cached = self._tree_cache.get(tree_sha)
        if cached is not None:
            return cached
        out: dict[str, str] = {}

        def walk(sha: str, prefix: str) -> None:
            kind, body = self.get(sha)
            if kind != "tree":
                raise GitError(f"{sha} is a {kind}, not a tree")
            i = 0
            while i < len(body):
                sp = body.index(b" ", i)
                nul = body.index(b"\0", sp)
                mode = body[i:sp]
                name = body[sp + 1 : nul].decode("utf-8")
                esha = body[nul + 1 : nul + 21].hex()
                i = nul + 21
                if mode == b"40000":
                    walk(esha, f"{prefix}{name}/")
                else:
                    out[f"{prefix}{name}"] = esha

        walk(tree_sha, "")
        if len(self._tree_cache) > 64:
            self._tree_cache.clear()
        self._tree_cache[tree_sha] = out
        return out

    # ------------------------------------------------------------------ commits / refs
    def commit(
        self, tree: str, parents: list[str], author: str, message: str, ts: int, email: str | None = None
    ) -> str:
        name = _clean_ident(author)
        mail = _clean_ident(email or f"{re.sub(r'[^A-Za-z0-9._-]', '_', name)}@trino-console.local")
        ident = f"{name} <{mail}> {int(ts)} +0000"
        lines = [f"tree {tree}", *[f"parent {p}" for p in parents], f"author {ident}", f"committer {ident}", "", ""]
        body = "\n".join(lines) + message.rstrip("\n") + "\n"
        return self.put("commit", body.encode("utf-8"))

    def read_commit(self, sha: str) -> Commit:
        kind, body = self.get(sha)
        if kind != "commit":
            raise GitError(f"{sha} is a {kind}, not a commit")
        head, _, message = body.decode("utf-8").partition("\n\n")
        tree = ""
        parents: list[str] = []
        author, email, ts = "", "", 0
        for line in head.split("\n"):
            key, _, val = line.partition(" ")
            if key == "tree":
                tree = val
            elif key == "parent":
                parents.append(val)
            elif key == "author":
                m = re.match(r"^(.*) <(.*)> (\d+) [+-]\d{4}$", val)
                if m:
                    author, email, ts = m.group(1), m.group(2), int(m.group(3))
        return Commit(sha, tree, tuple(parents), author, email, ts, message.rstrip("\n"))

    def head(self) -> str | None:
        ref = self.path / "refs" / "heads" / BRANCH
        if ref.exists():
            sha = ref.read_text().strip()
            return sha if _SHA_RE.match(sha) else None
        packed = self.path / "packed-refs"
        if packed.exists():
            for line in packed.read_text().splitlines():
                if line.endswith(f" refs/heads/{BRANCH}") and _SHA_RE.match(line.split(" ")[0]):
                    return line.split(" ")[0]
        return None

    def set_head(self, sha: str) -> None:
        ref = self.path / "refs" / "heads" / BRANCH
        ref.parent.mkdir(parents=True, exist_ok=True)
        tmp = ref.with_suffix(".lock")
        tmp.write_text(sha + "\n")
        os.replace(tmp, ref)

    def resolve(self, ref: str) -> str:
        """HEAD / a full sha / a unique sha prefix (>= 4 chars) -> full commit sha."""
        ref = (ref or "").strip()
        if ref.upper() == "HEAD":
            h = self.head()
            if h is None:
                raise NoSuchRef("repository has no commits yet")
            return h
        if _SHA_RE.match(ref):
            self.read_commit(ref)
            return ref
        if re.match(r"^[0-9a-f]{4,39}$", ref):
            d = self.path / "objects" / ref[:2]
            hits = [ref[:2] + p.name for p in d.iterdir() if p.name.startswith(ref[2:])] if d.is_dir() else []
            hits = [h for h in hits if _is_commit(self, h)]
            if len(hits) == 1:
                return hits[0]
            if len(hits) > 1:
                raise NoSuchRef(f"ambiguous ref {ref!r}")
        raise NoSuchRef(f"unknown ref {ref!r}")

    def log(self, limit: int = 50) -> list[Commit]:
        out: list[Commit] = []
        sha = self.head()
        while sha and len(out) < limit:
            c = self.read_commit(sha)
            out.append(c)
            sha = c.parents[0] if c.parents else None
        return out


def _is_commit(repo: GitRepo, sha: str) -> bool:
    try:
        return repo.get(sha)[0] == "commit"
    except (GitError, zlib.error):
        return False
