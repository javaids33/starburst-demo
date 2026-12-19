import io
import json
import zipfile

from console_api.features.bundle_export import format as fmt


def _build(key="k", files=None):
    return fmt.build(
        files or {"ddl/a.sql": b"x;\n", "schemas/b.sql": b"y;\n"},
        source_env="dev", created_at="2025-01-01T00:00:00Z", trino_version="484", selection={},
        providers=[{"id": "ddl", "order": 30}], required_secrets=["b.x", "a.y", "b.x"], key=key,
    )


def _rewrite(data: bytes, name: str, new: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as zi, zipfile.ZipFile(out, "w") as zo:
        for i in zi.infolist():
            zo.writestr(i.filename, new if i.filename == name else zi.read(i))
    return out.getvalue()


def test_roundtrip_signed_and_deterministic():
    a, m = _build()
    b, _ = _build()
    assert a == b
    assert fmt.verify(a, "k") == []
    assert m["required_secrets"] == ["a.y", "b.x"]
    assert [f["path"] for f in m["files"]] == ["ddl/a.sql", "schemas/b.sql"]
    assert m["format_version"] == 1 and len(m["signature"]) == 64


def test_tamper_file_detected():
    a, _ = _build()
    errs = fmt.verify(_rewrite(a, "ddl/a.sql", b"DROP;\n"), "k")
    assert any("sha256 mismatch" in e for e in errs)


def test_tamper_manifest_detected_by_signature():
    a, m = _build()
    m2 = dict(m, source_env="prod")
    errs = fmt.verify(_rewrite(a, "manifest.json", json.dumps(m2).encode()), "k")
    assert "signature mismatch" in errs


def test_wrong_key_unsigned_and_no_key():
    a, _ = _build()
    assert "signature mismatch" in fmt.verify(a, "other")
    assert fmt.verify(a, None) == ["bundle is signed but no verification key is configured"]
    u, m = _build(key=None)
    assert m["signature"] is None
    assert fmt.verify(u, None) == []
    assert fmt.verify(u, "k") == ["bundle is not signed"]


def test_extra_and_unsafe_files():
    a, _ = _build()
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(a)) as zi, zipfile.ZipFile(out, "w") as zo:
        for i in zi.infolist():
            zo.writestr(i.filename, zi.read(i))
        zo.writestr("ddl/extra.sql", b"z")
    assert "file not in manifest: ddl/extra.sql" in fmt.verify(out.getvalue(), "k")
    out2 = io.BytesIO()
    with zipfile.ZipFile(out2, "w") as zo:
        zo.writestr("../evil", b"z")
    assert "unsafe path" in fmt.verify(out2.getvalue(), None)[0]
    assert fmt.verify(b"not a zip", None) == ["not a zip file"]


def test_secret_refs_found_in_yaml_and_json():
    assert fmt.find_secret_refs("p/a.json", b'{"x": [{"$secret_ref": "s.k"}]}') == {"s.k"}
    assert fmt.find_secret_refs("p/a.yaml", b"x:\n  $secret_ref: s.k2\n") == {"s.k2"}
    assert fmt.find_secret_refs("p/a.sql", b"{}") == set()
