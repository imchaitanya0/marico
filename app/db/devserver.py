"""Where the PostgreSQL server comes from.

1. `DATABASE_URL` (env var or .env) - any PostgreSQL: Docker (see docker-compose.yml), Homebrew, RDS, Cloud SQL, ...
2. Otherwise a local embedded PostgreSQL server (real PostgreSQL binaries shipped by the `pixeltable-pgserver` dev
   dependency) is started under <project>/.pgdata. Data persists between runs; the server stops with the last process using it."""
from __future__ import annotations

from pathlib import Path

_SERVERS: dict[str, object] = {}  # keep references so the server is not stopped by garbage collection


class DatabaseUnavailable(RuntimeError):
    pass


def start_embedded(data_dir: str | Path) -> str:
    """Start (or join) an embedded PostgreSQL server in `data_dir`; returns its connection URL."""
    try:
        import pixeltable_pgserver as pgserver
    except ImportError as exc:
        raise DatabaseUnavailable(
            "No DATABASE_URL set and the embedded PostgreSQL helper is not installed. Either set DATABASE_URL "
            "(e.g. postgresql://marico:marico@localhost:5432/marico after `docker compose up -d`) or "
            "`pip install pixeltable-pgserver`.") from exc
    key = str(Path(data_dir).resolve())
    if key not in _SERVERS:
        _SERVERS[key] = pgserver.get_server(key)
    return _SERVERS[key].get_uri()


def resolve_url(database_url: str | None, data_dir: str | Path) -> str:
    return database_url or start_embedded(data_dir)
