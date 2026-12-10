"""Simulated spoken customer: speaks to the RUNNING server through the same audio endpoint the browser microphone uses.

For each line it (1) turns your text into customer speech with Sarvam TTS, (2) optionally converts it to webm/opus like Chrome's
microphone recording (needs ffmpeg), (3) POSTs it to /api/calls/{id}/audio, so the server runs STT -> Gemini -> tools -> PostgreSQL -> TTS.
It prints what the speech recogniser heard, what the agent answered, and the final order/tasks.

  Terminal 1:  .venv/bin/uvicorn app.main:app --port 8000
  Terminal 2:  .venv/bin/python scripts/voice_sim.py --retailer R003 --webm \
                   "haan main hi hoon" "Parachute 500 ml ke paanch piece chahiye" "haan confirm kar do"
  (no lines given = a default Hindi order)
Options: --base URL   --retailer ID   --webm (convert to webm/opus)   --save DIR (keep agent reply audio as wav files)
Spends a few paise of Sarvam credit and some Gemini free-tier requests."""
import argparse
import base64
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.adapters.sarvam import SarvamTTS, SpeechError
from app.config import Settings

ROOT = Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("lines", nargs="*")
ap.add_argument("--base", default="http://localhost:8000")
ap.add_argument("--retailer", default="R003")
ap.add_argument("--webm", action="store_true")
ap.add_argument("--save")
ap.add_argument("--language", help="language the customer speaks (default: the retailer's preferred language)")
a = ap.parse_args()


def http(path, method="GET", body=None, raw=None, ctype="application/json"):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(a.base + path, method=method, data=data, headers={"content-type": ctype})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r)


st = Settings.from_env_file(ROOT / ".env")
if not st.sarvam_api_key:
    sys.exit("SARVAM_API_KEY is not set in .env")
tts = SarvamTTS(st.sarvam_api_key)
retailer = next(r for r in http("/api/retailers") if r["id"] == a.retailer)
lang = a.language or retailer["language"]
lines = a.lines or ["haan ji main hi hoon", "Parachute 500 ml ke paanch piece chahiye", "haan, confirm kar do"]
save = Path(a.save) if a.save else None
if save:
    save.mkdir(parents=True, exist_ok=True)


def to_webm(wav: bytes) -> bytes:
    with tempfile.TemporaryDirectory() as d:
        src, dst = Path(d, "in.wav"), Path(d, "out.webm")
        src.write_bytes(wav)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-c:a", "libopus", str(dst)], check=True)
        return dst.read_bytes()


r = http("/api/calls", "POST", {"retailer_id": a.retailer})
cid = r["call_id"]
print(f"CALL {cid} to {retailer['name']} ({a.retailer}), customer speaks {lang}, format {'webm/opus' if a.webm else 'wav'}\n")
print(f"AGENT   : {r['reply'] or '(call blocked)'}")
for i, text in enumerate(lines, 1):
    if r["ended"]:
        print("(call already ended)")
        break
    try:
        wav = tts.speak(text, lang)
    except SpeechError as e:
        sys.exit(f"could not synthesise the customer's voice: {e}")
    audio, ctype = (to_webm(wav), "audio/webm;codecs=opus") if a.webm else (wav, "audio/wav")
    t0 = time.time()
    r = http(f"/api/calls/{cid}/audio", "POST", raw=audio, ctype=ctype)
    dt = time.time() - t0
    heard = r.get("user_text") or "(nothing recognised)"
    print(f"\nSAID    : {text}")
    print(f"HEARD   : {heard}   [confidence {r.get('confidence')}]")
    print(f"AGENT   : {r['reply']}   ({dt:.1f}s, spoke audio: {'yes' if r.get('audio_b64') else 'NO ' + ('(tts error)' if r.get('tts_error') else '')})")
    if save and r.get("audio_b64"):
        (save / f"agent_turn_{i}.wav").write_bytes(base64.b64decode(r["audio_b64"]))
    time.sleep(1)

s = http(f"/api/calls/{cid}")
print(f"\nCALL STATE: {s['call_state']} / {s['conv_state']}  end_reason={s['end_reason']}  language={s['language']}")
if s["submitted_orders"]:
    for o in s["submitted_orders"]:
        print("ORDER:", json.dumps({k: o[k] for k in ("order_id", "retailer_id", "distributor_id", "lines", "order_value", "status", "subject_to_distributor_confirmation")}, ensure_ascii=False))
elif s["order"] and s["order"]["lines"]:
    print("DRAFT (not confirmed):", json.dumps(s["order"]["lines"]))
for t in s["tasks"]:
    print(f"TASK: {t['type']} [{t['priority']}] {t['reason']}")
errs = [e.get("error") for e in s["events"] if e["event_type"] == "tool_call" and e.get("error")]
print("tool errors seen:", errs or "none")
if s["call_state"] != "ENDED":
    http(f"/api/calls/{cid}/end", "POST")
