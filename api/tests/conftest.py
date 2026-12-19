"""Helpers for api_core tests: build throwaway feature packages on disk."""

from __future__ import annotations

import secrets
import sys
import textwrap
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

FeatureSpec = dict[str, object]


@pytest.fixture
def feature_pkg(tmp_path: Path) -> Iterator[Callable[..., str]]:
    """make(features={id: init_source}, migrations={id: {filename: sql}}) -> importable package name.

    `init_source` is the body of features/<id>/__init__.py (dedented). `MIG` is predefined in it as the path of
    that feature's migrations directory.
    """
    created: list[str] = []
    sys.path.insert(0, str(tmp_path))

    def make(features: dict[str, str], migrations: dict[str, dict[str, str]] | None = None) -> str:
        pkg = f"sk_dummy_{secrets.token_hex(4)}"
        root = tmp_path / pkg
        root.mkdir()
        (root / "__init__.py").write_text("", encoding="utf-8")
        for fid, src in features.items():
            d = root / fid
            d.mkdir()
            header = (
                "from pathlib import Path\n"
                "from fastapi import APIRouter\n"
                "from starkey_api.core.feature import Feature\n"
                "MIG = Path(__file__).parent / 'migrations'\n"
            )
            (d / "__init__.py").write_text(header + textwrap.dedent(src), encoding="utf-8")
            for fname, sql in (migrations or {}).get(fid, {}).items():
                (d / "migrations").mkdir(exist_ok=True)
                (d / "migrations" / fname).write_text(textwrap.dedent(sql), encoding="utf-8")
        created.append(pkg)
        return pkg

    yield make

    sys.path.remove(str(tmp_path))
    for name in list(sys.modules):
        if any(name == p or name.startswith(p + ".") for p in created):
            del sys.modules[name]


def _simple_feature(
    fid: str,
    *,
    requires: list[str] | None = None,
    optional: list[str] | None = None,
    with_migrations: bool = False,
    extra: str = "",
) -> str:
    """Source for a feature that records its startup order in a shared list (tests.ORDER via builtins)."""
    mig = "MIG" if with_migrations else "None"
    return f"""
router = APIRouter()

@router.get("")
async def root():
    return {{"feature": "{fid}"}}

async def startup(ctx):
    import builtins
    builtins.__dict__.setdefault("_sk_order", []).append("{fid}")
{textwrap.indent(textwrap.dedent(extra), "")}
FEATURE = Feature(id="{fid}", title="{fid.upper()}", router=router, migrations_dir={mig},
                  on_startup=startup, requires={requires or []!r}, optional={optional or []!r})
"""


@pytest.fixture
def startup_order() -> Iterator[list[str]]:
    import builtins

    builtins.__dict__["_sk_order"] = []
    yield builtins.__dict__["_sk_order"]
    builtins.__dict__.pop("_sk_order", None)


@pytest.fixture
def simple_feature() -> Callable[..., str]:
    return _simple_feature
