"""Pytest setup for the seed scripts: make the scripts/seed modules importable and register markers."""

import sys
from pathlib import Path

SEED_DIR = Path(__file__).resolve().parents[1]
if str(SEED_DIR) not in sys.path:
    sys.path.insert(0, str(SEED_DIR))


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "integration: needs the shared Trino stack running"
    )
