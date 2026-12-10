"""Clear test data: orders, tasks, calls, transcripts, events and DNC/suppression entries created while running the system.
Reference data (retailers, products, stock, history, preferences) is NOT touched. Stock changed via the API is NOT restored:
run `scripts/init_db.py --force` afterwards to put stock back to the workbook values.

Run: .venv/bin/python scripts/reset_ops.py          (shows what would be deleted)
     .venv/bin/python scripts/reset_ops.py --yes    (deletes)
Stop the running server first (it keeps tasks and the DNC list in memory until restart)."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import Settings
from app.db.database import Database
from app.db.devserver import resolve_url
from app.db.seed import OPERATIONAL_TABLES, reset_operational

ROOT = Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("--yes", action="store_true", help="actually delete")
a = ap.parse_args()
db = Database(resolve_url(Settings.from_env_file(ROOT / ".env").database_url, ROOT / ".pgdata"))
counts = db.table_counts()
print("operational rows currently stored:")
for t in OPERATIONAL_TABLES:
    print(f"  {t:12} {counts.get(t, 0)}")
if not a.yes:
    print("\nNothing deleted. Re-run with --yes to delete these rows.")
    sys.exit(0)
print("\ndeleted:", reset_operational(db))
