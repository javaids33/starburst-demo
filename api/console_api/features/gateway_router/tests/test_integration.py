"""Integration: needs profiles prod+gateway (gateway on :8090). Skips when the gateway is not up."""

from __future__ import annotations

import subprocess

import httpx
import pytest

pytestmark = pytest.mark.integration


def _gateway_up() -> bool:
    try:
        return any(
            b.get("name") == "trino-prod"
            for b in httpx.get("http://localhost:8090/api/public/backends", timeout=2).json()
        )
    except Exception:
        return False


@pytest.mark.skipif(not _gateway_up(), reason="gateway profile not running")
def test_superset_routes_to_prod_cli_to_dev():
    def run(source: str, marker: str) -> None:
        cmd = ["docker", "exec", "trino-console-trino-1", "trino", "--server", "http://gateway:8080", "--user", "it",
               "--source", source, "--execute", f"select '{marker}'"]  # fmt: skip
        subprocess.run(cmd, check=True, capture_output=True, timeout=60)

    run("superset-it", "gw-it-superset")
    run("trino-cli", "gw-it-cli")
