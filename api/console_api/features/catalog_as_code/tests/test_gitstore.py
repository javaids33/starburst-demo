from __future__ import annotations

import shutil
import subprocess

import pytest

from console_api.features.catalog_as_code.gitstore import GitRepo, NoSuchRef, blob_sha


def _commit(r: GitRepo, files: dict[str, bytes], msg: str, parents: list[str], ts: int = 1_700_000_000) -> str:
    snap = {p: r.put_blob(b) for p, b in files.items()}
    sha = r.commit(r.write_tree(snap), parents, "alice", msg, ts)
    r.set_head(sha)
    return sha


def test_roundtrip_and_history(tmp_path):
    r = GitRepo(tmp_path / "repo")
    r.init()
    assert r.head() is None
    files = {"iceberg/s/t.table.json": b"{}\n", "iceberg/s/_schema.json": b"{}\n", "x.json": b"1\n"}
    a = _commit(r, files, "first", [])
    b = _commit(r, {"iceberg/s/t.table.json": b'{"a":1}\n'}, "second", [a], ts=1_700_000_100)
    assert r.head() == b
    log = r.log()
    assert [c.message for c in log] == ["second", "first"]
    assert log[0].author == "alice" and log[0].parents == (a,) and log[0].ts == 1_700_000_100
    tree = r.read_tree(log[1].tree)
    assert sorted(tree) == ["iceberg/s/_schema.json", "iceberg/s/t.table.json", "x.json"]
    assert r.blob(tree["x.json"]) == b"1\n"
    assert blob_sha(b"1\n") == tree["x.json"]
    assert r.resolve("HEAD") == b and r.resolve(b[:8]) == b and r.resolve(a) == a
    with pytest.raises(NoSuchRef):
        r.resolve("deadbeef")


def test_identical_content_gives_identical_tree(tmp_path):
    r = GitRepo(tmp_path / "r")
    r.init()
    files = {"b/z.json": b"z", "a.json": b"a", "b/y.json": b"y", "b.json": b"b"}
    t1 = r.write_tree({p: r.put_blob(d) for p, d in files.items()})
    t2 = r.write_tree({p: r.put_blob(d) for p, d in reversed(list(files.items()))})
    assert t1 == t2


@pytest.mark.skipif(shutil.which("git") is None, reason="git binary not installed")
def test_real_git_accepts_the_repository(tmp_path):
    r = GitRepo(tmp_path / "r.git")
    r.init()
    files = {
        "iceberg/s/t.table.json": b"{}\n",
        "iceberg/s.x/_schema.json": b"{}\n",
        "iceberg/s/_schema.json": b"{}\n",
    }
    a = _commit(r, files, "first", [])
    b = _commit(r, {"iceberg/s/t.table.json": b'{"a": 1}\n'}, "second\n\nbody", [a])
    git = ["git", f"--git-dir={r.path}"]
    run = lambda *args: subprocess.run([*git, *args], capture_output=True, text=True, check=True).stdout  # noqa: E731
    run("fsck", "--strict")
    assert run("rev-parse", "HEAD").strip() == b
    assert run("log", "--format=%an|%s").splitlines() == ["alice|second", "alice|first"]
    assert "iceberg/s/t.table.json" in run("ls-tree", "-r", "--name-only", "HEAD")
