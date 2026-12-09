"""Phase 4: Sarvam STT/TTS adapters (request shape, language mapping, error handling, key hygiene)."""
import base64

import pytest

from app.adapters.http import HttpStatusError, build_multipart
from app.adapters.sarvam import SarvamSTT, SarvamTTS, SpeechError, STT_CODES, TTS_CODES


def test_multipart_contains_fields_and_file():
    body, ctype = build_multipart({"model": "saaras:v4"}, ("file", "a.webm", b"BYTES", "audio/webm"))
    assert ctype.startswith("multipart/form-data; boundary=")
    assert b'name="model"' in body and b"saaras:v4" in body and b'filename="a.webm"' in body and b"BYTES" in body


def test_stt_request_and_result():
    seen = {}

    def transport(url, headers, fields, file, timeout):
        seen.update(url=url, headers=headers, fields=fields, file=file)
        return {"transcript": "do carton parachute", "language_code": "hi-IN"}

    stt = SarvamSTT("KEY", transport=transport)
    text, conf = stt.transcribe(b"AUDIO", "Hindi", content_type="audio/webm;codecs=opus")
    assert text == "do carton parachute" and conf == 1.0
    assert seen["url"] == "https://api.sarvam.ai/speech-to-text"
    assert seen["headers"] == {"api-subscription-key": "KEY"}
    assert seen["fields"]["language_code"] == "hi-IN" and seen["fields"]["model"] == "saaras:v4"
    assert seen["file"][1].endswith(".webm") and seen["file"][2] == b"AUDIO"


def test_stt_empty_transcript_is_zero_confidence_and_errors_degrade_to_empty():
    assert SarvamSTT("K", transport=lambda *a: {"transcript": "  "}).transcribe(b"x", "Tamil") == ("", 0.0)

    def boom(*a):
        raise HttpStatusError(429)

    assert SarvamSTT("K", transport=boom).transcribe(b"x", "Tamil") == ("", 0.0)


def test_stt_covers_assamese_and_odia():
    assert STT_CODES["Assamese"] == "as-IN" and STT_CODES["Odia"] == "od-IN"


def test_tts_request_and_decoding():
    seen = {}

    def transport(url, headers, body, timeout):
        seen.update(url=url, headers=headers, body=body)
        return {"audios": [base64.b64encode(b"WAVDATA").decode()]}

    tts = SarvamTTS("KEY", transport=transport)
    assert tts.speak("namaste", "Tamil") == b"WAVDATA"
    assert seen["url"] == "https://api.sarvam.ai/text-to-speech"
    assert seen["headers"]["api-subscription-key"] == "KEY"
    assert seen["body"]["language_code"] == "ta-IN" and seen["body"]["text"] == "namaste"
    assert seen["body"]["model"] == "bulbul:v3"


def test_tts_has_no_assamese_and_rejects_it_and_overlong_text():
    assert "Assamese" not in TTS_CODES and "Odia" in TTS_CODES
    tts = SarvamTTS("K", transport=lambda *a: {"audios": []})
    with pytest.raises(SpeechError):
        tts.speak("x", "Assamese")
    with pytest.raises(SpeechError):
        tts.speak("x" * 2501, "Hindi")


def test_tts_failures_raise_speecherror_without_key():
    def boom(*a):
        raise HttpStatusError(402)

    with pytest.raises(SpeechError) as e:
        SarvamTTS("SECRETKEY", transport=boom).speak("hi", "Hindi")
    assert "SECRETKEY" not in str(e.value) and "402" in str(e.value)
    with pytest.raises(SpeechError):
        SarvamTTS("K", transport=lambda *a: {"audios": []}).speak("hi", "Hindi")


def test_missing_key_rejected_and_repr_hides_key():
    with pytest.raises(SpeechError):
        SarvamSTT("")
    assert "KEY" not in repr(SarvamTTS("KEY")) and "KEY" not in repr(SarvamSTT("KEY"))
