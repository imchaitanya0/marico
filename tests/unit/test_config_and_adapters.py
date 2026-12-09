"""Phase 1.1: config (secret hygiene) and swappable adapters with mocks."""
import pytest

from app.adapters.llm import LLMError, ScriptedLLM
from app.adapters.stt import FakeSTT
from app.adapters.tts import FakeTTS
from app.config import Settings


# ---- config ----------------------------------------------------------------
def test_settings_load_from_env_file(tmp_path):
    f = tmp_path / ".env"
    f.write_text("SARVAM_API_KEY=sk_test_123\nANTHROPIC_API_KEY=\n")
    s = Settings.from_env_file(f)
    assert s.sarvam_api_key == "sk_test_123"
    assert s.anthropic_api_key is None  # empty means not configured


def test_settings_repr_never_leaks_secrets(tmp_path):
    f = tmp_path / ".env"
    f.write_text("SARVAM_API_KEY=sk_test_SECRET\n")
    s = Settings.from_env_file(f)
    assert "sk_test_SECRET" not in repr(s)
    assert "sk_test_SECRET" not in str(s)


def test_settings_missing_file_gives_empty_settings(tmp_path):
    s = Settings.from_env_file(tmp_path / "absent.env")
    assert s.sarvam_api_key is None


def test_settings_ignores_comments_and_blank_lines(tmp_path):
    f = tmp_path / ".env"
    f.write_text("# comment\n\nSARVAM_API_KEY=abc\n")
    assert Settings.from_env_file(f).sarvam_api_key == "abc"


def test_stock_freshness_limit_has_a_safe_default():
    assert Settings().inventory_max_age_days == 2


# ---- scripted LLM ----------------------------------------------------------
def test_scripted_llm_replays_in_order_and_records_calls():
    llm = ScriptedLLM(["hello", "bye"])
    assert llm.complete([{"role": "user", "content": "hi"}]) == "hello"
    assert llm.complete([{"role": "user", "content": "ok"}]) == "bye"
    assert len(llm.calls) == 2


def test_scripted_llm_raises_when_script_exhausted():
    llm = ScriptedLLM(["only"])
    llm.complete([])
    with pytest.raises(LLMError):
        llm.complete([])


# ---- fake voice ------------------------------------------------------------
def test_fake_stt_returns_text_and_confidence():
    stt = FakeSTT([("500 ml ke 15", 0.93)])
    text, conf = stt.transcribe(b"audio", "hi-IN")
    assert (text, conf) == ("500 ml ke 15", 0.93)


def test_fake_tts_returns_bytes_and_records_language():
    tts = FakeTTS()
    audio = tts.speak("Namaste", "hi-IN")
    assert isinstance(audio, bytes) and audio
    assert tts.spoken == [("Namaste", "hi-IN")]
