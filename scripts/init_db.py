"""Create the tables and load reference data from the workbook into PostgreSQL.
Run: .venv/bin/python scripts/init_db.py [--force] [--url postgresql://...]
URL order: --url, DATABASE_URL in .env, else the embedded dev server under .pgdata.
--force refreshes reference rows (retailers, products, stock, history, preferences) in place; orders, tasks and calls are untouched."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import Settings
from app.db.database import Database
from app.db.devserver import resolve_url
from app.db.seed import seed_from_workbook

ROOT = Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("--force", action="store_true")
ap.add_argument("--url")
a = ap.parse_args()
url = resolve_url(a.url or Settings.from_env_file(ROOT / ".env").database_url, ROOT / ".pgdata")
db = Database(url)
print(f"PostgreSQL {db.server_version()}  ({'DATABASE_URL' if (a.url or Settings.from_env_file(ROOT / '.env').database_url) else 'embedded dev server in .pgdata'})")
print("seeded from workbook" if seed_from_workbook(db, ROOT / "Marico_Synthetic_Data.xlsx", a.force) else "already seeded (use --force to refresh reference data)")
for table, n in db.table_counts().items():
    print(f"  {table:24} {n}")
