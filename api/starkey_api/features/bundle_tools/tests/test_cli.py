"""scripts/skbundle.py: offline verify/inspect/checklist/unpack/pack/diff, with network disabled.

The CLI is loaded from the repo's scripts/ directory and checked against the API's own format module so the two
stay byte-compatible.
"""

from __future__ import annotations

import importlib.util
import io
import socket
import sys
from pathlib import Path
from types import ModuleType

import pytest

from starkey_api.features.bundle_export import format as fmt

KEY = "unit-test-key"
SCRIPT = Path(__file__).resolve().parents[5] / "scripts" / "skbundle.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("skbundle_under_test", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


sk = _load()

FILES = {
    "ddl/iceberg/demo/v.sql": b"CREATE VIEW iceberg.demo.v AS\nSELECT id FROM iceberg.demo.t\n",
    "schemas/iceberg/demo.sql": b"CREATE SCHEMA IF NOT EXISTS iceberg.demo;\n",
    "business_logic/rules.json": b'{\n  "conn": {\n    "$secret_ref": "svc.token"\n  }\n}\n',
}
PROVIDERS = [{"id": "schemas", "order": 20}, {"id": "ddl", "order": 30}, {"id": "business_logic", "order": 60}]


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch):
    def boom(*a, **k):
        raise AssertionError("network access attempted by an offline command")

    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "create_connection", boom)


@pytest.fixture
def signed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("STARKEY_BUNDLE_KEY", KEY)
    data, _ = fmt.build(
        FILES,
        source_env="dev",
        created_at="2026-01-01T00:00:00Z",
        trino_version="484",
        selection={"schemas": ["iceberg.demo"]},
        providers=PROVIDERS,
        required_secrets=["svc.token"],
        key=KEY,
    )
    p = tmp_path / "dev.skbundle"
    p.write_bytes(data)
    return p


def test_verify_good_then_modified_then_unsigned_env(signed: Path, tmp_path: Path, monkeypatch, no_network, capsys):
    assert sk.main(["verify", str(signed)]) == 0
    assert "OK" in capsys.readouterr().out
    assert fmt.verify(signed.read_bytes(), KEY) == []  # API agrees

    bad = tmp_path / "bad.skbundle"
    bad.write_bytes(_retouch(signed.read_bytes(), "ddl/iceberg/demo/v.sql", b"-- evil\n"))
    assert sk.main(["verify", str(bad)]) == 1
    assert "sha256 mismatch for ddl/iceberg/demo/v.sql" in capsys.readouterr().out

    monkeypatch.delenv("STARKEY_BUNDLE_KEY")
    assert sk.main(["verify", str(signed)]) == 1  # signed bundle, no key: cannot be checked


def _retouch(zip_bytes: bytes, path: str, new: bytes) -> bytes:
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zi, zipfile.ZipFile(out, "w") as zo:
        for i in zi.infolist():
            zo.writestr(i.filename, new if i.filename == path else zi.read(i))
    return out.getvalue()


def test_inspect_and_checklist_list_every_secret(signed: Path, tmp_path: Path, no_network, capsys):
    assert sk.main(["inspect", str(signed)]) == 0
    out = capsys.readouterr().out
    assert "source_env:     dev" in out and "signed:         yes" in out and "ddl" in out
    assert sk.main(["inspect", "--json", str(signed)]) == 0
    assert b'"format_version": 1' in capsys.readouterr().out.encode()
    checklist = tmp_path / "list.md"
    assert sk.main(["checklist", str(signed), "--out", str(checklist)]) == 0
    text = checklist.read_text(encoding="utf-8")
    assert "- [ ] svc.token" in text and "- [ ] ddl: 1 file(s)" in text


def test_unpack_pack_round_trip_is_byte_identical_and_double_unpack_is_stable(signed, tmp_path, no_network, capsys):
    tree_a = tmp_path / "tree"
    assert sk.main(["unpack", str(signed), str(tree_a)]) == 0
    assert (tree_a / "manifest.json").exists() and (tree_a / "ddl" / "iceberg" / "demo" / "v.sql").exists()
    tree_b = tmp_path / "tree_b"
    assert sk.main(["unpack", str(signed), str(tree_b)]) == 0
    assert sk.main(["unpack", str(signed), str(tree_b)]) == 2  # refuses a non-empty dir without --force
    assert sk.main(["unpack", str(signed), str(tree_b), "--force"]) == 0
    assert sk.tree_of_dir(tree_a) == sk.tree_of_dir(tree_b)

    repacked = tmp_path / "repacked.skbundle"
    assert sk.main(["pack", str(tree_a), str(repacked)]) == 0
    assert repacked.read_bytes() == signed.read_bytes()  # deterministic: same key, same manifest, same zip
    assert fmt.verify(repacked.read_bytes(), KEY) == []


def test_pack_after_edit_resigns_and_api_verifies(signed, tmp_path, no_network):
    tree = tmp_path / "t"
    sk.main(["unpack", str(signed), str(tree)])
    (tree / "ddl" / "iceberg" / "demo" / "v.sql").write_bytes(b"CREATE VIEW iceberg.demo.v AS SELECT 1\n")
    out = tmp_path / "edited.skbundle"
    assert sk.main(["pack", str(tree), str(out)]) == 0
    assert fmt.verify(out.read_bytes(), KEY) == []
    assert sk.verify_bundle(out.read_bytes(), KEY) == []


def test_pack_without_key_drops_signature_with_warning(signed, tmp_path, monkeypatch, no_network, capsys):
    tree = tmp_path / "t"
    sk.main(["unpack", str(signed), str(tree)])
    monkeypatch.delenv("STARKEY_BUNDLE_KEY")
    out = tmp_path / "unsigned.skbundle"
    assert sk.main(["pack", str(tree), str(out)]) == 0
    assert "unsigned" in capsys.readouterr().err
    assert fmt.read(out.read_bytes())[0]["signature"] is None


def test_diff_identical_and_changed(signed, tmp_path, no_network, capsys):
    assert sk.main(["diff", str(signed), str(signed)]) == 0
    assert "identical" in capsys.readouterr().out
    tree = tmp_path / "t"
    sk.main(["unpack", str(signed), str(tree)])
    (tree / "ddl" / "iceberg" / "demo" / "v.sql").write_bytes(
        b"CREATE VIEW iceberg.demo.v AS\nSELECT id, name FROM iceberg.demo.t\n"
    )
    assert sk.main(["diff", str(signed), str(tree)]) == 1
    out = capsys.readouterr().out
    assert "M ddl/iceberg/demo/v.sql" in out
    assert "+SELECT id, name FROM iceberg.demo.t" in out and "-SELECT id FROM iceberg.demo.t" in out
    assert sk.main(["diff", "--stat", str(signed), str(tree)]) == 1
    assert "-" not in capsys.readouterr().out.split("\n")[0]


def test_bad_input_exit_codes(tmp_path, no_network, capsys):
    junk = tmp_path / "junk.skbundle"
    junk.write_bytes(b"not a zip")
    assert sk.main(["inspect", str(junk)]) == 2
    assert sk.main(["verify", str(tmp_path / "missing.skbundle")]) == 2
    assert sk.main(["diff", str(junk), str(junk)]) == 2
