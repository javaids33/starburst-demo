"""The .skbundle container: a deterministic zip with a manifest.json (producer contract, format_version 1).

manifest.json: {format_version, source_env, created_at, trino_version, selection, providers:[{id, order}],
files:[{path, sha256, size}], required_secrets:[ref], signature}. `signature` is hmac-sha256 (hex) over the
canonical manifest (sorted-key JSON indent 2, signature field removed) or null when no key is configured.
Everything is deterministic: sorted entry names, fixed zip timestamps, LF JSON.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import posixpath
import zipfile
from typing import Any

import yaml

from starkey_api.core.bundles import dump_json

FORMAT_VERSION = 1
MANIFEST = "manifest.json"
KEY_ENV = "STARKEY_BUNDLE_KEY"
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)
MAX_ENTRIES = 5000
MAX_TOTAL_BYTES = 256 * 1024 * 1024


class BundleFormatError(ValueError):
    pass


def bundle_key() -> str | None:
    k = os.environ.get(KEY_ENV)
    return k if k else None


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_manifest(manifest: dict[str, Any]) -> bytes:
    body = {k: v for k, v in manifest.items() if k != "signature"}
    return dump_json(body)


def sign(manifest: dict[str, Any], key: str) -> str:
    return hmac.new(key.encode("utf-8"), canonical_manifest(manifest), hashlib.sha256).hexdigest()


def safe_path(path: str) -> bool:
    if not path or path.startswith("/") or "\\" in path or "\x00" in path:
        return False
    norm = posixpath.normpath(path)
    return norm == path and not norm.startswith("..") and norm != "."


def find_secret_refs(path: str, content: bytes) -> set[str]:
    """Collect {"$secret_ref": "<scope>.<key>"} references from JSON/YAML files."""
    refs: set[str] = set()
    low = path.lower()
    if not low.endswith((".json", ".yaml", ".yml")):
        return refs
    try:
        doc = json.loads(content) if low.endswith(".json") else yaml.safe_load(content)
    except (ValueError, yaml.YAMLError):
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


def build(
    files: dict[str, bytes],
    *,
    source_env: str,
    created_at: str,
    trino_version: str,
    selection: dict[str, Any],
    providers: list[dict[str, Any]],
    required_secrets: list[str],
    key: str | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Return (zip bytes, manifest). Raises BundleFormatError on unsafe or reserved paths."""
    for p in files:
        if not safe_path(p) or p == MANIFEST:
            raise BundleFormatError(f"invalid bundle path {p!r}")
    manifest: dict[str, Any] = {
        "format_version": FORMAT_VERSION,
        "source_env": source_env,
        "created_at": created_at,
        "trino_version": trino_version,
        "selection": selection,
        "providers": sorted(providers, key=lambda p: (p["order"], p["id"])),
        "files": [{"path": p, "sha256": sha256_hex(files[p]), "size": len(files[p])} for p in sorted(files)],
        "required_secrets": sorted(set(required_secrets)),
        "signature": None,
    }
    if key:
        manifest["signature"] = sign(manifest, key)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name, data in [(MANIFEST, dump_json(manifest)), *((p, files[p]) for p in sorted(files))]:
            zi = zipfile.ZipInfo(name, _ZIP_TIME)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            zi.create_system = 3
            zf.writestr(zi, data)
    return buf.getvalue(), manifest


def read(data: bytes) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Parse a bundle into (manifest, {path: bytes}). Raises BundleFormatError when it is not a bundle."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise BundleFormatError("not a zip file") from e
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
            raise BundleFormatError("bundle too large")
        files: dict[str, bytes] = {}
        for zi in infos:
            if zi.is_dir():
                continue
            if not safe_path(zi.filename):
                raise BundleFormatError(f"unsafe path in bundle: {zi.filename!r}")
            if zi.filename in files:
                raise BundleFormatError(f"duplicate entry {zi.filename!r}")
            files[zi.filename] = zf.read(zi)
    raw = files.pop(MANIFEST, None)
    if raw is None:
        raise BundleFormatError("manifest.json missing")
    try:
        manifest = json.loads(raw)
    except ValueError as e:
        raise BundleFormatError("manifest.json is not valid JSON") from e
    if not isinstance(manifest, dict):
        raise BundleFormatError("manifest.json must be an object")
    return manifest, files


def verify(data: bytes, key: str | None = None) -> list[str]:
    """Check structure, file digests and the signature. Returns error strings (empty = valid).

    With a key the bundle must carry a valid signature; without a key a present signature cannot be checked
    and is reported.
    """
    try:
        manifest, files = read(data)
    except BundleFormatError as e:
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
        errors.append("bundle is signed but no verification key is configured")
    return errors
