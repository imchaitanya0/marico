"""Live provider check (spends a few paise of Sarvam credit and a few Gemini free-tier requests).
Run: .venv/bin/python scripts/live_check.py   Prints statuses only, never keys."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.adapters.gemini import GeminiLLM
from app.adapters.sarvam import SarvamSTT, SarvamTTS, SpeechError
from app.config import Settings
from app.main import build_service

PHRASES = {"Hindi": "नमस्ते, मुझे दो कार्टन पैराशूट चाहिए", "Tamil": "வணக்கம், எனக்கு இரண்டு பெட்டி வேண்டும்",
           "Odia": "ନମସ୍କାର, ମୋତେ ଦୁଇଟି କାର୍ଟନ୍ ଦରକାର", "English": "Hello, I need two cartons of Parachute"}
st = Settings.from_env_file(Path(__file__).resolve().parent.parent / ".env")

print("== Gemini")
try:
    print(" ", GeminiLLM(st.gemini_api_key).complete([{"role": "user", "content": 'Reply JSON {"say":"ok"}'}]).strip())
except Exception as e:
    print("  FAIL", e)

print("== Sarvam TTS -> STT round trip")
tts, stt = SarvamTTS(st.sarvam_api_key), SarvamSTT(st.sarvam_api_key)
for lang, text in PHRASES.items():
    try:
        audio = tts.speak(text, lang)
        heard, conf = stt.transcribe(audio, lang, "audio/wav")
        print(f"  {lang:8} tts {len(audio):>7}B  stt -> {heard!r} conf={conf}")
    except SpeechError as e:
        print(f"  {lang:8} FAIL {e}")
try:
    tts.speak("x", "Assamese")
except SpeechError as e:
    print("  Assamese TTS:", e, "(expected: fallback to Hindi)")

print("== Full agent turn (Gemini + engine, text mode)")
svc = build_service(st)
r = svc.start_call("R003"); print("  agent:", r["reply"])
t = svc.text_turn(r["call_id"], "haan ji, main hi hoon"); print("  agent:", t["reply"])
t = svc.text_turn(r["call_id"], "mujhe aaj ka recommendation batao"); print("  agent:", t["reply"])
print("  events:", [e["event_type"] for e in svc.state(r["call_id"])["events"]])
