"""Phase 4: Gemini free-tier hygiene: current default model, client-side RPM cap, model fallback."""
import pytest

from app.adapters.gemini import DEFAULT_MODEL, GeminiLLM
from app.adapters.http import HttpStatusError
from app.adapters.llm import LLMError

OK = {"candidates": [{"content": {"parts": [{"text": '{"say":"hi"}'}]}}]}
MSG = [{"role": "user", "content": "x"}]


def test_default_model_is_a_current_flash_lite():
    assert DEFAULT_MODEL == "gemini-3.5-flash-lite"
    assert GeminiLLM("K").model == DEFAULT_MODEL


def test_retired_or_rate_limited_model_falls_back_to_next():
    seen = []

    def transport(url, headers, body, timeout):
        seen.append(url)
        if "model-a" in url:
            raise HttpStatusError(404)
        return OK

    llm = GeminiLLM("K", model="model-a", fallback_models=("model-b",), transport=transport)
    assert llm.complete(MSG) == '{"say":"hi"}'
    assert "model-a" in seen[0] and "model-b" in seen[1]
    llm.complete(MSG)  # a dead model is skipped on later calls
    assert "model-b" in seen[2]


def test_429_on_every_model_is_reported_as_rate_limited():
    def transport(*a):
        raise HttpStatusError(429)

    with pytest.raises(LLMError) as e:
        GeminiLLM("K", model="a", fallback_models=("b",), transport=transport).complete(MSG)
    assert "rate" in str(e.value).lower()


def test_client_side_rpm_cap_sleeps_instead_of_calling_too_fast():
    now = [0.0]
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        now[0] += s

    llm = GeminiLLM("K", model="a", max_rpm=2, transport=lambda *a: OK, clock=lambda: now[0], sleep=sleep)
    for _ in range(3):
        llm.complete(MSG)
    assert len(sleeps) == 1 and 59 <= sleeps[0] <= 61


def test_non_http_error_does_not_leak_key():
    def boom(*a):
        raise HttpStatusError(500)

    with pytest.raises(LLMError) as e:
        GeminiLLM("SECRETKEY", fallback_models=(), transport=boom).complete(MSG)
    assert "SECRETKEY" not in str(e.value)
