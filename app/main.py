"""Entry point: `.venv/bin/uvicorn app.main:app --port 8000`.
Reference data, stock, orders, tasks, DNC list, calls and events all live in PostgreSQL (DATABASE_URL in .env, or an embedded
dev server under .pgdata when it is unset). The workbook is only used to seed an empty database. Providers come from .env."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.adapters.gemini import GeminiLLM
from app.adapters.llm import LLMError, ScriptedLLM
from app.adapters.sarvam import SarvamSTT, SarvamTTS
from app.api import create_app
from app.config import Settings
from app.core.eligibility import SuppressionList
from app.core.oms import MockOMS, Outbox
from app.core.tasks import TaskStore
from app.db.database import Database
from app.db.devserver import resolve_url
from app.db.seed import load_dataset_from_db, seed_from_workbook
from app.db.stores import CallStore, DbInventory, DbOrderStore, DbSuppressionRepo, DbTaskRepo
from app.voice.service import CallService

ROOT = Path(__file__).resolve().parent.parent
WORKBOOK = ROOT / "Marico_Synthetic_Data.xlsx"


@dataclass
class Stack:
    service: CallService
    db: Database
    inventory: DbInventory
    orders: DbOrderStore
    tasks: DbTaskRepo
    calls: CallStore
    admin_api_key: str | None = None


def open_database(url: str | None = None, workbook: Path = WORKBOOK, schema: str | None = None) -> Database:
    """Connect to PostgreSQL (starting the embedded dev server if no URL is given) and seed reference data if the DB is empty."""
    db = Database(resolve_url(url, ROOT / ".pgdata"), schema)
    seed_from_workbook(db, workbook)  # no-op when already seeded
    return db


def build_stack(settings: Settings | None = None, db: Database | None = None, llm=None, stt=None, tts=None, oms=None) -> Stack:
    st = settings or Settings.from_env_file(ROOT / ".env")
    db = db or open_database(st.database_url)
    ds = load_dataset_from_db(db)
    sup = SuppressionList(DbSuppressionRepo(db))
    order_store, task_repo, calls = DbOrderStore(db), DbTaskRepo(db), CallStore(db)
    inventory = DbInventory(db, date.today(), st.inventory_max_age_days)
    if llm is None:
        try:
            llm = GeminiLLM(st.gemini_api_key, max_rpm=st.gemini_max_rpm)
        except LLMError:  # no key: the app still boots, every turn degrades to the safe re-ask line
            llm = ScriptedLLM([])
    if stt is None and st.sarvam_api_key:
        stt = SarvamSTT(st.sarvam_api_key)
    if tts is None and st.sarvam_api_key:
        tts = SarvamTTS(st.sarvam_api_key)
    service = CallService(ds, inventory, Outbox(oms or MockOMS(), store=order_store), TaskStore(ds, sup, task_repo), sup, llm, stt, tts,
                          event_sink=calls, call_store=calls)
    return Stack(service, db, inventory, order_store, task_repo, calls, st.admin_api_key)


def build_service(settings: Settings | None = None) -> CallService:
    return build_stack(settings).service


def app_factory():
    stack = build_stack()
    return create_app(stack.service, stack, stack.admin_api_key)


app = app_factory()
