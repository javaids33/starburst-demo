#!/usr/bin/env python3
"""tcbundle: offline tool for Trino Console promotion bundles (.tcbundle).

Stdlib only. verify, inspect, checklist, unpack, pack and diff never touch the network, so they work
on an air-gapped host. export and import talk to a Trino Console API over HTTP (--api URL).

Format (must match console_api/features/bundle_export/format.py, format_version 1): a deterministic zip
with manifest.json (sorted-key JSON, indent 2, LF) and files under '<provider>/'. The signature is
hmac-sha256 (hex) over the canonical manifest (signature removed), keyed by env CONSOLE_BUNDLE_KEY.

Exit codes: 0 ok (for diff: identical), 1 verification failed or bundles differ or HTTP error,
2 usage error or unreadable input.

Examples:
  python scripts/tcbundle.py verify prod.tcbundle
  python scripts/tcbundle.py unpack prod.tcbundle ./prod-tree && git -C ./prod-tree init
  python scripts/tcbundle.py pack ./prod-tree prod.tcbundle
  python scripts/tcbundle.py diff old.tcbundle new.tcbundle
  python scripts/tcbundle.py export --api http://localhost:8700 --schema iceberg.demo --out demo.tcbundle
  python scripts/tcbundle.py import demo.tcbundle --api http://staging:8700
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import hmac
import io
import json
import os
import posixpath
import shutil
import sys
import uuid
import zipfile
from pathlib import Path
from typing import Any

FORMAT_VERSION = 1
MANIFEST = "manifest.json"
KEY_ENV = "CONSOLE_BUNDLE_KEY"
TOKEN_ENV = "CONSOLE_TOKEN"
USER_ENV = "CONSOLE_USER"
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)
MAX_ENTRIES = 5000
MAX_TOTAL_BYTES = 256 * 1024 * 1024


class BundleError(Exception):
    """Input is not a readable bundle or tree (exit 2)."""


# ---------------------------------------------------------------- format primitives


def dump_json(obj: Any) -> bytes:
    """Deterministic JSON, identical to core.bundles.dump_json."""
    return (
        json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False, default=str)
        + "\n"
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_path(path: str) -> bool:
    if not path or path.startswith("/") or "\\" in path or "\x00" in path:
        return False
    norm = posixpath.normpath(path)
    return norm == path and not norm.startswith("..") and norm != "."


def canonical_manifest(manifest: dict[str, Any]) -> bytes:
    return dump_json({k: v for k, v in manifest.items() if k != "signature"})


def sign(manifest: dict[str, Any], key: str) -> str:
    return hmac.new(
        key.encode("utf-8"), canonical_manifest(manifest), hashlib.sha256
    ).hexdigest()


def bundle_key() -> str | None:
    return os.environ.get(KEY_ENV) or None


def secret_refs_json(path: str, content: bytes) -> set[str]:
    """{"$secret_ref": "<scope>.<key>"} references in JSON files (YAML files are not scanned offline)."""
    refs: set[str] = set()
    if not path.lower().endswith(".json"):
        return refs
    try:
        doc = json.loads(content)
    except ValueError:
        return refs

    def walk(o: Any) -> None:
        if isinstance(o, dict):
            if set(o) == {"$secret_ref"} and isinstance(o["$secret_ref"], str):
                refs.add(o["$secret_ref"])
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(doc)
    return refs


def build_bundle(
    files: dict[str, bytes],
    *,
    base: dict[str, Any],
    required_secrets: list[str],
    key: str | None,
) -> tuple[bytes, dict[str, Any]]:
    """Deterministic zip plus manifest. `base` carries source_env, created_at, trino_version, selection, providers."""
    for p in files:
        if not safe_path(p) or p == MANIFEST:
            raise BundleError(f"invalid bundle path {p!r}")
    manifest: dict[str, Any] = {
        "format_version": FORMAT_VERSION,
        "source_env": base["source_env"],
        "created_at": base["created_at"],
        "trino_version": base["trino_version"],
        "selection": base["selection"],
        "providers": sorted(base["providers"], key=lambda p: (p["order"], p["id"])),
        "files": [
            {"path": p, "sha256": sha256_hex(files[p]), "size": len(files[p])}
            for p in sorted(files)
        ],
        "required_secrets": sorted(set(required_secrets)),
        "signature": None,
    }
    if key:
        manifest["signature"] = sign(manifest, key)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name, data in [
            (MANIFEST, dump_json(manifest)),
            *((p, files[p]) for p in sorted(files)),
        ]:
            zi = zipfile.ZipInfo(name, _ZIP_TIME)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            zi.create_system = 3
            zf.writestr(zi, data)
    return buf.getvalue(), manifest


def read_zip(data: bytes) -> tuple[bytes, dict[str, Any], dict[str, bytes]]:
    """Return (raw manifest bytes, manifest, {path: bytes}) for a bundle."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise BundleError("not a zip file") from e
    with zf:
        infos = zf.infolist()
        if (
            len(infos) > MAX_ENTRIES
            or sum(i.file_size for i in infos) > MAX_TOTAL_BYTES
        ):
            raise BundleError("bundle too large")
        files: dict[str, bytes] = {}
        for zi in infos:
            if zi.is_dir():
                continue
            if not safe_path(zi.filename):
                raise BundleError(f"unsafe path in bundle: {zi.filename!r}")
            if zi.filename in files:
                raise BundleError(f"duplicate entry {zi.filename!r}")
            files[zi.filename] = zf.read(zi)
    raw = files.pop(MANIFEST, None)
    if raw is None:
        raise BundleError("manifest.json missing")
    try:
        manifest = json.loads(raw)
    except ValueError as e:
        raise BundleError("manifest.json is not valid JSON") from e
    if not isinstance(manifest, dict):
        raise BundleError("manifest.json must be an object")
    return raw, manifest, files


def verify_bundle(data: bytes, key: str | None) -> list[str]:
    """Structure, per-file sha256 and size, and HMAC when a key is set. Same rules as the API's verify."""
    try:
        _, manifest, files = read_zip(data)
    except BundleError as e:
        return [str(e)]
    errors: list[str] = []
    if manifest.get("format_version") != FORMAT_VERSION:
        errors.append(f"unsupported format_version {manifest.get('format_version')!r}")
    listed = manifest.get("files")
    if not isinstance(listed, list):
        errors.append("manifest.files must be a list")
        listed = []
    seen: set[str] = set()
    for f in listed:
        path = f.get("path") if isinstance(f, dict) else None
        if not isinstance(path, str):
            errors.append("manifest file entry without path")
            continue
        seen.add(path)
        content = files.get(path)
        if content is None:
            errors.append(f"missing file {path}")
        elif f.get("sha256") != sha256_hex(content):
            errors.append(f"sha256 mismatch for {path}")
        elif f.get("size") != len(content):
            errors.append(f"size mismatch for {path}")
    for p in sorted(set(files) - seen):
        errors.append(f"file not in manifest: {p}")
    sig = manifest.get("signature")
    if key:
        if not sig:
            errors.append("bundle is not signed")
        elif not hmac.compare_digest(str(sig), sign(manifest, key)):
            errors.append("signature mismatch")
    elif sig:
        errors.append(
            f"bundle is signed but {KEY_ENV} is not set; signature cannot be checked"
        )
    return errors


def load_bundle(path: Path) -> tuple[bytes, bytes, dict[str, Any], dict[str, bytes]]:
    """(zip bytes, raw manifest bytes, manifest, {path: bytes})."""
    try:
        data = path.read_bytes()
    except OSError as e:
        raise BundleError(f"cannot read {path}: {e}") from e
    raw, manifest, files = read_zip(data)
    return data, raw, manifest, files


def tree_of_dir(root: Path) -> dict[str, bytes]:
    """Every regular file under root, keyed by its posix relative path (deterministic walk)."""
    if not root.is_dir():
        raise BundleError(f"not a directory: {root}")
    out: dict[str, bytes] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            rel = p.relative_to(root).as_posix()
            if not safe_path(rel):
                raise BundleError(f"unsafe path in tree: {rel!r}")
            out[rel] = p.read_bytes()
    if MANIFEST not in out:
        raise BundleError(f"{root} has no {MANIFEST}")
    return out


def load_any(path_str: str) -> dict[str, bytes]:
    """A bundle file or an unpacked directory, as {path: bytes} including manifest.json."""
    path = Path(path_str)
    if path.is_dir():
        return tree_of_dir(path)
    _, raw, _, files = load_bundle(path)
    return {**files, MANIFEST: raw}


# ---------------------------------------------------------------- commands


def cmd_verify(args: argparse.Namespace) -> int:
    try:
        data = Path(args.bundle).read_bytes()
    except OSError as e:
        print(f"error: cannot read {args.bundle}: {e}", file=sys.stderr)
        return 2
    errors = verify_bundle(data, bundle_key())
    if errors:
        print(f"FAILED {args.bundle}")
        for e in errors:
            print(f"  - {e}")
        return 1
    print(f"OK {args.bundle}")
    return 0


def _summary(manifest: dict[str, Any]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for f in manifest.get("files") or []:
        if isinstance(f, dict) and isinstance(f.get("path"), str):
            pid = f["path"].split("/", 1)[0]
            counts[pid] = counts.get(pid, 0) + 1
    return {
        "source_env": manifest.get("source_env"),
        "created_at": manifest.get("created_at"),
        "trino_version": manifest.get("trino_version"),
        "signed": bool(manifest.get("signature")),
        "providers": [
            p.get("id") for p in manifest.get("providers") or [] if isinstance(p, dict)
        ],
        "files_by_provider": counts,
        "total_files": sum(counts.values()),
        "required_secrets": list(manifest.get("required_secrets") or []),
        "selection": manifest.get("selection") or {},
    }


def cmd_inspect(args: argparse.Namespace) -> int:
    _, _, manifest, _ = load_bundle(Path(args.bundle))
    if args.json:
        sys.stdout.buffer.write(dump_json(manifest))
        return 0
    s = _summary(manifest)
    print(f"bundle:         {args.bundle}")
    print(f"source_env:     {s['source_env']}")
    print(f"created_at:     {s['created_at']}")
    print(f"trino_version:  {s['trino_version']}")
    print(f"signed:         {'yes' if s['signed'] else 'no'}")
    print(f"files:          {s['total_files']}")
    for pid, n in s["files_by_provider"].items():
        print(f"  {pid:<16} {n}")
    print(f"required_secrets: {', '.join(s['required_secrets']) or '(none)'}")
    return 0


def cmd_checklist(args: argparse.Namespace) -> int:
    _, _, manifest, files = load_bundle(Path(args.bundle))
    listed = {str(r) for r in manifest.get("required_secrets") or []}
    scanned: dict[str, set[str]] = {}
    for path, data in files.items():
        for ref in secret_refs_json(path, data):
            scanned.setdefault(ref, set()).add(path)
    refs = sorted(listed | set(scanned))
    lines = ["# Carry with the media", "", "## Items"]
    for pid, n in _summary(manifest)["files_by_provider"].items():
        lines.append(f"- [ ] {pid}: {n} file(s)")
    lines += ["", "## Secrets to supply on the target (never shipped in the bundle)"]
    lines += [f"- [ ] {ref}" for ref in refs] or ["- (none)"]
    text = "\n".join(lines) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8", newline="\n")
    else:
        sys.stdout.write(text)
    return 0


def cmd_unpack(args: argparse.Namespace) -> int:
    _, raw, _, files = load_bundle(Path(args.bundle))
    dest = Path(args.dir)
    if dest.exists() and any(dest.iterdir()):
        if not args.force:
            print(
                f"error: {dest} is not empty; pass --force to replace it",
                file=sys.stderr,
            )
            return 2
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    tree = {MANIFEST: raw, **files}
    for rel in sorted(tree):
        target = dest.joinpath(*rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(tree[rel])
    print(f"unpacked {len(files)} file(s) to {dest}")
    return 0


def cmd_pack(args: argparse.Namespace) -> int:
    root = Path(args.dir)
    tree = tree_of_dir(root)
    try:
        manifest = json.loads(tree.pop(MANIFEST))
    except ValueError as e:
        print(f"error: {MANIFEST} is not valid JSON: {e}", file=sys.stderr)
        return 2
    if not isinstance(manifest, dict):
        print(f"error: {MANIFEST} must be an object", file=sys.stderr)
        return 2
    required = {str(r) for r in manifest.get("required_secrets") or []}
    for path, data in tree.items():
        required |= secret_refs_json(path, data)
    key = bundle_key()
    if manifest.get("signature") and not key:
        print(
            f"warning: input was signed but {KEY_ENV} is not set; the output is unsigned",
            file=sys.stderr,
        )
    try:
        data, _ = build_bundle(
            tree,
            base={
                "source_env": manifest.get("source_env"),
                "created_at": manifest.get("created_at"),
                "trino_version": manifest.get("trino_version"),
                "selection": manifest.get("selection") or {},
                "providers": manifest.get("providers") or [],
            },
            required_secrets=sorted(required),
            key=key,
        )
    except (BundleError, KeyError, TypeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    Path(args.bundle).write_bytes(data)
    print(f"packed {len(tree)} file(s) into {args.bundle}")
    return 0


def _line_text(data: bytes) -> list[str]:
    return data.decode("utf-8", "replace").splitlines(keepends=True)


def cmd_diff(args: argparse.Namespace) -> int:
    try:
        left = load_any(args.a)
        right = load_any(args.b)
    except BundleError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    paths = sorted(set(left) | set(right))
    changed = 0
    for path in paths:
        lb, rb = left.get(path), right.get(path)
        if lb == rb:
            continue
        changed += 1
        status = "A" if lb is None else "D" if rb is None else "M"
        print(f"{status} {path}")
        if args.stat:
            continue
        fromfile = f"a/{path}" if lb is not None else "/dev/null"
        tofile = f"b/{path}" if rb is not None else "/dev/null"
        sys.stdout.writelines(
            difflib.unified_diff(
                _line_text(lb or b""),
                _line_text(rb or b""),
                fromfile,
                tofile,
                n=args.context,
            )
        )
    print(f"{changed} file(s) differ" if changed else "identical")
    return 1 if changed else 0


# ---------------------------------------------------------------- HTTP (export / import)


def _api_headers(
    args: argparse.Namespace, accept: str = "application/json"
) -> dict[str, str]:
    headers = {"Accept": accept}
    user = args.user or os.environ.get(USER_ENV)
    if user:
        headers["X-Console-User"] = user
    token = os.environ.get(TOKEN_ENV)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _http(
    method: str, url: str, headers: dict[str, str], body: bytes | None = None
) -> bytes:
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:500]
        raise RuntimeError(f"HTTP {e.code} from {url}: {detail}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"cannot reach {url}: {e.reason}") from e


def _base(api: str) -> str:
    return api.rstrip("/")


def cmd_export(args: argparse.Namespace) -> int:
    body = dump_json(
        {
            "catalogs": args.catalog or [],
            "schemas": args.schema or [],
            "providers": args.provider or [],
        }
    )
    headers = _api_headers(args)
    headers["Content-Type"] = "application/json"
    try:
        created = json.loads(
            _http(
                "POST", f"{_base(args.api)}/api/v1/bundle_export/exports", headers, body
            )
        )
        blob = _http(
            "GET",
            f"{_base(args.api)}/api/v1/bundle_export/exports/{created['id']}/download",
            _api_headers(args, "application/zip"),
        )
    except (RuntimeError, ValueError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    Path(args.out).write_bytes(blob)
    print(f"exported {created['id']} -> {args.out} (sha256 {sha256_hex(blob)})")
    return 0


def _multipart(field: str, filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
        "Content-Type: application/zip\r\n\r\n"
    ).encode()
    tail = f"\r\n--{boundary}--\r\n".encode()
    return head + content + tail, f"multipart/form-data; boundary={boundary}"


def cmd_import(args: argparse.Namespace) -> int:
    try:
        data = Path(args.bundle).read_bytes()
    except OSError as e:
        print(f"error: cannot read {args.bundle}: {e}", file=sys.stderr)
        return 2
    body, ctype = _multipart("file", Path(args.bundle).name, data)
    headers = _api_headers(args)
    headers["Content-Type"] = ctype
    try:
        plan = json.loads(
            _http(
                "POST", f"{_base(args.api)}/api/v1/bundle_import/plans", headers, body
            )
        )
    except (RuntimeError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    items = plan.get("items") or []
    actions: dict[str, int] = {}
    for it in items:
        if isinstance(it, dict):
            actions[str(it.get("action"))] = actions.get(str(it.get("action")), 0) + 1
    print(f"plan {plan.get('id', '?')} created on {args.api}")
    print(
        "items: "
        + (", ".join(f"{k}={v}" for k, v in sorted(actions.items())) or "none")
    )
    print(
        "dry run only: review and apply in the Trino Console UI (Admin > Promotion > Import)"
    )
    return 0


# ---------------------------------------------------------------- argparse


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tcbundle", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser(
        "verify", help="check sha256s, structure and HMAC (exit 1 on failure)"
    )
    v.add_argument("bundle")
    v.set_defaults(fn=cmd_verify)

    i = sub.add_parser("inspect", help="print the manifest summary")
    i.add_argument("bundle")
    i.add_argument("--json", action="store_true", help="print the raw manifest as JSON")
    i.set_defaults(fn=cmd_inspect)

    c = sub.add_parser(
        "checklist", help="markdown checklist: item counts and secrets to supply"
    )
    c.add_argument("bundle")
    c.add_argument("--out", help="write to this file instead of stdout")
    c.set_defaults(fn=cmd_checklist)

    u = sub.add_parser(
        "unpack", help="unpack to a deterministic tree (manifest.json + provider dirs)"
    )
    u.add_argument("bundle")
    u.add_argument("dir")
    u.add_argument(
        "--force", action="store_true", help="replace the directory if it is not empty"
    )
    u.set_defaults(fn=cmd_unpack)

    k = sub.add_parser(
        "pack",
        help="pack a tree back into a bundle (recomputes files, sizes, hashes, signature)",
    )
    k.add_argument("dir")
    k.add_argument("bundle")
    k.set_defaults(fn=cmd_pack)

    d = sub.add_parser(
        "diff", help="diff two bundles or unpacked trees (exit 1 when they differ)"
    )
    d.add_argument("a")
    d.add_argument("b")
    d.add_argument(
        "--stat", action="store_true", help="list changed files only, no unified diff"
    )
    d.add_argument("-U", "--context", type=int, default=3)
    d.set_defaults(fn=cmd_diff)

    def add_api(sp: argparse.ArgumentParser) -> None:
        sp.add_argument(
            "--api",
            required=True,
            help="Trino Console API base URL, e.g. http://localhost:8700",
        )
        sp.add_argument(
            "--user", help=f"X-Console-User header (default: env {USER_ENV})"
        )

    e = sub.add_parser(
        "export", help="create an export on a Trino Console API and download it"
    )
    add_api(e)
    e.add_argument("--catalog", action="append", help="repeatable")
    e.add_argument("--schema", action="append", help="catalog.schema, repeatable")
    e.add_argument(
        "--provider", action="append", help="provider id, repeatable (default: all)"
    )
    e.add_argument("--out", required=True, help="output .tcbundle path")
    e.set_defaults(fn=cmd_export)

    im = sub.add_parser(
        "import", help="upload a bundle to a Trino Console API as a dry-run plan"
    )
    im.add_argument("bundle")
    add_api(im)
    im.set_defaults(fn=cmd_import)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.fn(args))
    except BundleError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
