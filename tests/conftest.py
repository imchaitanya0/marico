import os
import shutil
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKBOOK = ROOT / "Marico_Synthetic_Data.xlsx"


@pytest.fixture(scope="session")
def workbook_path() -> Path:
    return WORKBOOK


@pytest.fixture(scope="session")
def ds(workbook_path):
    from app.core.data import load_dataset

    return load_dataset(workbook_path)


@pytest.fixture(scope="session")
def pg_url():
    """A real PostgreSQL server for the whole test run: TEST_DATABASE_URL if set, else an embedded server in a temp dir
    (kept short: unix socket paths are limited to ~100 characters)."""
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        yield url
        return
    from app.db.devserver import start_embedded

    d = tempfile.mkdtemp(prefix="pgt")
    try:
        yield start_embedded(d)
    finally:
        # the embedded server stops with the process; the data dir is only removed once nothing is using it
        shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def db(pg_url, workbook_path):
    """Seeded database in its own throw-away schema."""
    from app.db.database import Database
    from app.db.seed import seed_from_workbook

    d = Database.temporary(pg_url)
    seed_from_workbook(d, workbook_path)
    yield d
    d.drop()


@pytest.fixture
def empty_db(pg_url):
    from app.db.database import Database

    d = Database.temporary(pg_url)
    yield d
    d.drop()


@pytest.fixture
def pg_backend(pg_url):
    """Run scenario/drill Worlds on PostgreSQL for the duration of a test."""
    from app.eval.runner import TempDatabases, use_db_backend

    temps = TempDatabases(pg_url)
    use_db_backend(temps)
    yield
    use_db_backend(None)
    temps.cleanup()


@pytest.fixture(autouse=True)
def _no_llm_retry_sleep(monkeypatch):
    monkeypatch.setattr("app.agent.engine.LLM_RETRY_DELAY", 0)
