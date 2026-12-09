"""Entry point: `.venv/bin/uvicorn app.main:app --port 8000`. Providers come from the git-ignored .env."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from app.adapters.gemini import GeminiLLM
from app.adapters.llm import LLMError, ScriptedLLM
from app.adapters.sarvam import SarvamSTT, SarvamTTS
from app.api import create_app
from app.config import Settings
from app.core.data import load_dataset
from app.core.eligibility import SuppressionList
from app.core.inventory import SnapshotInventory
from app.core.oms import MockOMS, Outbox
from app.core.tasks import TaskStore
from app.voice.service import CallService

ROOT = Path(__file__).resolve().parent.parent


def build_service(settings: Settings | None = None) -> CallService:
    st = settings or Settings.from_env_file(ROOT / ".env")
    ds = load_dataset(ROOT / "Marico_Synthetic_Data.xlsx")
    sup = SuppressionList()
    try:
        llm = GeminiLLM(st.gemini_api_key)
    except LLMError:  # no key: the app still boots, every turn degrades to the safe re-ask line
        llm = ScriptedLLM([])
    stt = SarvamSTT(st.sarvam_api_key) if st.sarvam_api_key else None
    tts = SarvamTTS(st.sarvam_api_key) if st.sarvam_api_key else None
    return CallService(ds, SnapshotInventory(ds, date.today(), st.inventory_max_age_days),
                       Outbox(MockOMS(), path=ROOT / "orders_outbox.json"), TaskStore(ds, sup), sup, llm, stt, tts)


def app_factory():
    return create_app(build_service())


app = app_factory()
