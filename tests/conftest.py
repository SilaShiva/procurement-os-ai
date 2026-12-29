"""Shared fixtures: fresh seeded SQLite DB per test (tmp file, WAL)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from procurement.db.schema import (  # noqa: E402
    create_all, make_engine, make_session_factory,
)
from procurement.db.seed import seed_database  # noqa: E402


@pytest.fixture()
def db():
    engine = make_engine("sqlite:///:memory:")
    create_all(engine)
    s = make_session_factory(engine)()
    seed_database(s)
    yield s
    s.close()


@pytest.fixture()
def fresh_db_path(tmp_path):
    """A file-backed DB path for multi-connection tests (concurrency)."""
    p = tmp_path / "test_proc.db"
    url = f"sqlite:///{p}"
    engine = make_engine(url)
    create_all(engine)
    s = make_session_factory(engine)()
    seed_database(s)
    s.close()
    return url
