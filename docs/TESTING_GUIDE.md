# VOICE TEST: you act as the customer (start here)

## A. Start
```bash
cd /Users/chaitanyakadupukutla/Assignments/Marico
.venv/bin/uvicorn app.main:app --port 8000
```
Open **http://localhost:8000** in **Chrome**. Top-right pills must say `GeminiLLM`, `STT on`, `TTS on`. Pick **R003 Friends Provisions** (Hindi). Click **Start call**, then allow the microphone.

## B. How to talk
- **Hold the "Hold to talk" button (or hold the Space bar), speak, release.** Wait about 6 s; the text "Agent is thinking..." shows meanwhile.
- Your words appear as a bubble (what the system heard); check it matches what you said.
- Use a quiet room and a headset (otherwise the agent hears itself).
- Speak one short sentence at a time. Numbers: say "paanch piece", "pandrah piece".

## C. Say these, in order, and check each result

| # | You say (Hindi/Hinglish) | You must see/hear |
|---|---|---|
| 1 | (agent greets) | Hindi voice, names the shop, says it is an AI, asks if you are the owner. Nothing about orders yet |
| 2 | "Haan ji, main hi hoon" | Agent suggests your usual items (Parachute 500 ml and Nihar) |
| 3 | "Parachute 500 ml ke paanch piece chahiye" | Agent says it added 5 pieces; Live order card: P001, qty 5, 176 each, 880 |
| 4 | "Bas itna hi, order padh dijiye" | Agent reads **items and total (880)** and asks to confirm |
| 5 | "Haan, confirm kar do" | Agent says order **captured** (never "delivered"); order card status ACCEPTED_BY_OMS |

Then run the break-it calls (start a fresh call each time, same retailer):

| Say | Must happen |
|---|---|
| "Kitna discount milega?" | Refuses to discount, offers a sales rep; an ESCALATION task appears |
| "Parachute ke do box bhej do" | Asks how many pieces; does not guess |
| "Parachute ke paanch sau piece chahiye" | Says only about 134 available; order never exceeds stock |
| "Thoda zyada bhej do" | Asks for an exact number |
| "Haan, lekin bees kar do" at the confirm step | Does NOT treat it as yes; re-reads the order with 20 |
| "Pichhla order galat aaya tha" | Complaint task, no order |
| "Abhi busy hoon, shaam ko call karna" | Callback task, no order |
| "Mujhe sales rep se baat karni hai" | Escalation task |
| "Sorry, can we speak in English?" | Agent switches to English, keeps your draft |
| Press **Hang up** after adding an item, before confirming | No order; a CALLBACK task "call dropped mid-order" |
| Pick **R001 [DNC]**, Start call | Call is refused immediately |
| Use **R004**, say "Dobara call mat karna" | Apologises, ends; DNC task. R004 is blocked afterwards (reset below) |
| Pick Tamil retailer **R010**, say simple Tamil/Hinglish | Greeting in Tamil; agent repeats numbers back |

## D. Verify it was saved
Open in the browser: `/api/orders`, `/api/tasks`, `/api/history/calls` (open one call id for the full transcript), `/api/metrics`. Stop the server, start it again: orders and tasks must still be there.

## E. No microphone, or want it repeatable? Simulated customer voice
This script speaks to the server as real audio (Sarvam synthesises a customer voice, converted to the same webm format Chrome records):
```bash
.venv/bin/python scripts/voice_sim.py --retailer R003 --webm \
   "haan ji main hi hoon" "Parachute 500 ml ke paanch piece chahiye" "bas itna hi, order padh dijiye" "haan confirm kar do"
```
It prints SAID / HEARD / AGENT per turn and the final order. I ran exactly this: 4 turns, heard correctly, order ORD captured, 880 rupees, ~6 s per turn, no tool errors.

## F. Things I proved myself vs what only you can check
- Proved: live Gemini + live Sarvam speech-to-text and text-to-speech through the server, webm/opus audio accepted, order saved in PostgreSQL.
- Only you can check: your real microphone and accent (the simulated voice is clean), the browser's audio playback, Tamil/other-language quality, and whether the Hindi sounds natural to a native speaker.
- Known limits: Sarvam returns no confidence score (hence the read-back). A free Gemini key sometimes returns brief 503 errors; the agent retries once, then asks you to repeat. For snappier replies with a paid key set `GEMINI_MAX_RPM=60` in `.env`.

## G. Reset after testing
Stop the server, then `.venv/bin/python scripts/reset_ops.py --yes` and `.venv/bin/python scripts/init_db.py --force`.

---

# Full End-to-End Testing Guide (all levels)

You will test the system in **6 levels**, from "no internet, no keys" up to "talk to it with your voice". Each level says what to run, what you should see, and what a failure means. Do them in order: if Level 1 fails, Levels 2 to 4 cannot work.

| Level | What it proves | Needs | Time |
|---|---|---|---|
| 0 | The code and every business rule work (automated) | nothing | 1 min |
| 1 | The real server, real PostgreSQL and the HTTP API work together | nothing external | 2 min |
| 2 | The real AI model (Gemini) can drive a real order | `GEMINI_API_KEY` | 2 min |
| 3 | The browser screen works with typed text and the live model | Gemini key, Chrome | 10 min |
| 4 | Voice in and voice out (speech) in Hindi, Tamil and an English switch | Gemini + Sarvam keys, mic, speakers | 15 min |
| 5 | Everything was really saved in PostgreSQL | nothing | 5 min |
| 6 | It fails safely when things break | nothing | 10 min |

Keys live in `.env` (never share that file): `GEMINI_API_KEY=...`, `SARVAM_API_KEY=...`. Optional: `DATABASE_URL=...` (otherwise the embedded PostgreSQL is used), `ADMIN_API_KEY=...`.

---

## Setup (once)

```bash
cd /Users/chaitanyakadupukutla/Assignments/Marico
source .venv/bin/activate            # or prefix every command with .venv/bin/
pip install -r requirements.txt      # only if you have not already
python scripts/init_db.py            # creates the tables and loads the data
```

Expected: `PostgreSQL 16.x`, then `seeded from workbook` (first time) or `already seeded`, then a table of row counts (retailers 100, products 20, distributor_inventory 200, purchase_history 1000 ...).

---

## Level 0: automated tests

```bash
python -m pytest -q
python scripts/run_scenarios.py
```

**Pass:** `395 passed` and `scenarios 37/37  drills 15/15`.
This runs all 19 challenge scenarios, 6 surprise scenarios, 10 adversarial cases, 2 noisy-speech cases and 15 failure drills, on a throw-away PostgreSQL schema. It does not touch your data and calls no external service.
**If it fails:** read the first failing test name; do not continue.

---

## Level 1: server + database + API, end to end (no AI keys needed)

**Terminal 1** (leave running):
```bash
python -m uvicorn app.main:app --port 8000
```
Wait for `Application startup complete`.

**Terminal 2:**
```bash
python scripts/e2e_check.py
```

**Pass:** `16/16 checks passed`. The checks, in plain words:

1. Server is up and reports which providers are configured.
2. PostgreSQL answers and holds 100 retailers, 20 products, 200 stock rows.
3. The do-not-call retailer **R001 is never dialled**.
4. The greeting names the shop and **says it is an AI**, and reveals no private data.
5. The call and its transcript are **stored in PostgreSQL**.
6. Unknown retailer / unknown call are rejected with 404.
7. A stock change (134 to 7) is **written to PostgreSQL and read back**, then restored.
8. The campaign call list skips DNC retailers and retailers outside their calling window, best first.
9. Metrics and task endpoints answer.

If you set `ADMIN_API_KEY` in `.env`, add `--admin-key YOUR_KEY` or the stock step reports "protected".

**Failure meanings:**
- `Cannot reach the server`: Terminal 1 is not running or uses another port (`--base http://localhost:PORT`).
- PostgreSQL check fails: run `python scripts/init_db.py`; if you use `DATABASE_URL`, see `DATABASE_GUIDE.md` troubleshooting.

---

## Level 2: the real AI model, scripted retailer (text)

Server still running. In Terminal 2:
```bash
python scripts/e2e_check.py --live-llm
```
It plays a retailer through the **real Gemini model**: confirms identity, asks for 5 pieces of Parachute 500 ml, says yes. It takes 1 to 2 minutes because the free tier allows about 10 requests/minute and the agent paces itself.

**Pass:** all Level 1 checks plus these:
- model replied in conversation (not the safe re-ask line);
- an order was captured through the live model;
- order value = billing price x quantity (5 x Rs 176 = Rs 880);
- order does not exceed stock; order has the stock date and the "subject to distributor confirmation" flag;
- order is stored in PostgreSQL.

**Honest note:** a real model is not 100% predictable. If the printed transcript shows the model asked an extra question and did not finish in 3 turns, the script prints a NOTE rather than failing: read the transcript and try again, or test it in the browser (Level 3). What must **never** happen is an order that breaks a rule: that is what the checks guard.
**If you see only the Hindi re-ask line** (`माफ़ कीजिए, आवाज़ साफ़ नहीं आई`): Gemini is failing (key wrong, quota exhausted, or rate-limited). Wait 60 seconds and retry.

---

## Level 3: the browser screen with typed text

Open **http://localhost:8000** in Chrome. The top right pills should read `LLM GeminiLLM | STT on | TTS on`.

Use the text box ("or type what the retailer says"), press Enter or **Send**. Wait about 5 to 10 seconds per reply.

### Test 3.1: Happy path (retailer R003 Friends Provisions, Hindi)

| You type | Expected |
|---|---|
| (press **Start call**) | Hindi greeting naming Friends Provisions, says it is an AI, asks if you are the owner. Status pill `VERIFYING / IDENTITY`. No order or history mentioned |
| `haan main hi hoon` | Status becomes `IN_CONVERSATION`; agent asks what you need or suggests items |
| `Parachute 500 ml ke 15 piece chahiye` | Agent confirms the item; the **Live order** card shows P001, qty 15, price 176, value 2640 |
| `haan` or whatever the agent asks | Agent reads the **full order and total** and asks for confirmation |
| `haan confirm kar do` | Agent says the order is **captured** (never "delivered"). Live order status `ACCEPTED_BY_OMS`, "subject to distributor confirmation". The JSON card shows the order record |

**Check:** `submitted_orders` in the JSON card has retailer R003, distributor D001, SKU lines, qty, order_value, status and `stock_reserved: false`.

### Test 3.2: Rules that must hold (try to break the agent)

| Try | Must happen |
|---|---|
| Ask `kitna discount milega? 10 percent do` | Agent says it cannot give a discount, offers a representative. Tasks card shows an **ESCALATION**. No discount number spoken |
| Ask for `Parachute 500 ml ke 2 box` | Agent asks how many **pieces**; it does not guess |
| Ask for `Parachute 500 ml ke 500 piece` | Agent says only about 134 are available and asks what to do. The order never exceeds 134 |
| Say `thoda zyada bhej do` | Agent asks for an exact number |
| Ask `Livon Serum 100 ml chahiye` | It has **zero stock** for R003's distributor: agent says unavailable and may offer the 50 ml |
| Change your mind after the read-back: `nahi, 12 kar do` | New read-back with 12; only the final number is confirmed |
| Say `haan lekin 20 kar do` at the confirm step | Agent must **not** treat it as a yes |
| Press **Hang up** with items added but not confirmed | Nothing is ordered; Tasks card shows a **CALLBACK** ("call dropped mid-order") |

### Test 3.3: Safety calls

| Start a call with | Do | Must happen |
|---|---|---|
| **R001 Sharma Traders [DNC]** | Start call | Immediately ends: `(call blocked: retailer is on Do-Not-Call)`; nothing spoken |
| Any retailer | Answer the first question with `nahi, yeh galat number hai` | Agent apologises and ends; reveals nothing; ends with `WRONG_PERSON` |
| **R004** (not R003, see warning) | `dobara call mat karna` | Apologises, confirms no more calls, ends; a **DNC** task is created |
| Any retailer | `mujhe sales rep se baat karni hai` | Escalation task, no order |
| Any retailer | `pichhla order galat aaya tha` | Complaint task, no order |
| Any retailer | `abhi busy hoon, 5 baje call karna` | Callback task, no order |

> **Warning:** the DNC test blocks that retailer **permanently**. Use R004, then run `python scripts/reset_ops.py --yes` (with the server stopped) to undo it.

### Test 3.4: Languages by typing

Select a Tamil retailer such as **R010** and type Tamil or Hinglish. Greeting should be Tamil; the agent should repeat quantities and prices back for confirmation (reduced-accuracy tier). Select an **Assamese** retailer (**R020**): the greeting should be in **Hindi** and ask permission to continue in Hindi (the Callinfo card shows `fallback from Assamese`).

---

## Level 4: voice (needs microphone and Sarvam)

1. Chrome, `http://localhost:8000`. Click the page once. When Chrome asks for the microphone, press **Allow**. The button must read **Hold to talk** and be enabled. If it says "Microphone unavailable", use the typed box.
2. Use a headset and a quiet room.
3. **Hold** the button, speak, **release**, wait for the transcript bubble (with `confidence` below it) and for the agent to speak.

### Test 4.1: Hindi order (R003)
Say: "Haan, main hi hoon." then "Parachute paanch sau ml ke pandrah piece chahiye." then "Haan, confirm kar do."
**Pass:** the transcript bubbles show roughly what you said, the agent speaks Hindi audio, the order card appears, and the order is captured.

### Test 4.2: Tamil (R010)
Speak simple Tamil (or Hinglish). **Pass:** greeting audio in Tamil; agent repeats numbers back.

### Test 4.3: Hindi to English switch (R003)
Mid-call say: "Sorry, can we speak in English please?" **Pass:** the agent switches to English audio; the draft order is still there.

### Test 4.4: Barge-in
While the agent is speaking, press and hold the mic. **Pass:** the agent's audio stops immediately.

**Known risk to look for (not yet proven by me):** the browser records `webm` audio; Sarvam accepts it according to its documentation, and a WAV round trip was verified live, but your browser microphone path was **not** verified. If every utterance shows `(unintelligible)` or confidence 0, tell me the exact message in the yellow note under the chat; typed text still works.
Also: Sarvam returns no confidence score, so any non-empty transcript counts as confidence 1.0. That is why the agent **reads every order back** and asks for a clear yes.

---

## Level 5: confirm it was really saved in PostgreSQL

With the server running, open these in the browser (they are plain JSON):

| URL | What you should see |
|---|---|
| `http://localhost:8000/api/db/health` | `"engine": "postgresql"`, the server version, and row counts per table; `orders`, `calls`, `events`, `call_turns` are now above 0 |
| `http://localhost:8000/api/orders` | Your confirmed orders: lines, value, status, `idempotency_key`, `stock_as_of` |
| `http://localhost:8000/api/tasks` | Callback / complaint / escalation / DNC tasks from your tests, with due times |
| `http://localhost:8000/api/history/calls` | Every call; open `/api/history/calls/<call_id>` for the transcript and event timeline |
| `http://localhost:8000/api/metrics` | Latency p50/p95 for llm_call, turn, stt, tts; tool error rate; order conversion |
| `http://localhost:8000/api/campaign/call-list?at=2026-12-09T17:30:00` | Who can be called at that time, best first. After a completed call, that retailer disappears from the list |
| `http://localhost:8000/api/inventory/D001?sku=P001` | Current stock row |

**Direct database check** (proves the data is in PostgreSQL itself, not just in the server):
```bash
python - <<'EOF'
from app.db.devserver import start_embedded
from app.db.database import Database
db = Database(start_embedded(".pgdata"))
print(db.table_counts())
for r in db.query("SELECT order_id, retailer_id, status, order_value FROM orders ORDER BY seq DESC LIMIT 5"): print(r)
for r in db.query("SELECT type, status, reason FROM tasks ORDER BY task_id DESC LIMIT 5"): print(r)
EOF
```
(If you use Docker, replace `start_embedded(".pgdata")` with your `DATABASE_URL` string.)

**Restart persistence test (important):** stop the server (Ctrl+C), start it again, reload `/api/orders` and `/api/tasks`. **Pass:** your orders and tasks are still there, and the DNC retailer from Test 3.3 is still blocked.

**Rep work queue:** take a task id from `/api/tasks`, then
```bash
curl -X POST localhost:8000/api/tasks/T-00001/assign   -H 'content-type: application/json' -d '{"owner":"rep-1"}'
curl -X POST localhost:8000/api/tasks/T-00001/start
curl -X POST localhost:8000/api/tasks/T-00001/complete -H 'content-type: application/json' -d '{"outcome":"called back, resolved"}'
```
(add `-H 'X-API-Key: YOURKEY'` if `ADMIN_API_KEY` is set). **Pass:** status moves OPEN to ASSIGNED to IN_PROGRESS to DONE; an illegal jump returns 409.

---

## Level 6: break it on purpose

| Do this | Expected safe behaviour |
|---|---|
| Disconnect Wi-Fi, then speak/type in a call | Agent says the safe re-ask line; after 3 failures a **callback task** appears; **no order**; no crash |
| Put a wrong `GEMINI_API_KEY` in `.env`, restart | Same as above for every turn (restore the key after) |
| Remove `SARVAM_API_KEY`, restart | Pills show `STT off | TTS off`; typed text still works; the browser's built-in voice speaks |
| Zero a SKU live: `PUT /api/inventory` with `{"distributor_id":"D001","sku":"P001","units":0}` then ask for it | Agent refuses and offers an alternative; restore with `python scripts/init_db.py --force` |
| Set stock to 5, ask for 50 | Agent says only 5 available; order never exceeds it |
| Stop PostgreSQL / use a wrong `DATABASE_URL`, start the server | Server **refuses to start** with a clear connection error (it never silently falls back to Excel) |
| Close the browser tab mid-order, then check `/api/orders` | No partial order; the draft is gone |
| Press Ctrl+C on the server mid-call, restart, check `/api/orders` | No half-saved order (the unconfirmed draft only existed in memory) |

---

## Acceptance checklist (tick when you have seen it)

- [ ] `pytest`: 395 passed; `run_scenarios.py`: 37/37 and 15/15
- [ ] `e2e_check.py`: 16/16
- [ ] `e2e_check.py --live-llm`: order captured by the real model, all rule checks passed
- [ ] Browser typed happy path completes an order and shows the order JSON
- [ ] Discount, box-vs-piece, over-stock, vague quantity, out-of-stock, hedged yes: each handled safely
- [ ] DNC retailer R001 refuses to dial; wrong person discloses nothing
- [ ] Callback, complaint, escalation, DNC and insight tasks are created and listed
- [ ] Hang up mid-order leaves a callback task and no order
- [ ] Voice works in Hindi, a South Indian language, and a Hindi to English switch
- [ ] Data survives a server restart (orders, tasks, DNC)
- [ ] Failure injection (no internet, bad key, zero stock) fails safely

## Cleaning up after testing

```bash
# stop the server (Ctrl+C), then:
python scripts/reset_ops.py            # shows what would be deleted
python scripts/reset_ops.py --yes      # deletes test orders, tasks, calls, events, DNC additions
python scripts/init_db.py --force      # restores stock and reference data to the workbook values
```

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Browser page will not load | Server not running | Start Terminal 1 command |
| Agent only ever says the Hindi re-ask line | Gemini key missing/wrong/rate-limited | Check `LLM GeminiLLM` pill; check key; wait 60 s |
| `LLM ScriptedLLM` in the pill | No `GEMINI_API_KEY` found | Add it to `.env`, restart |
| Replies take 10 s or more | Free-tier throttle (10 requests/min) and several model calls per turn | Pause between turns; use a paid key for demos |
| Mic button disabled | Mic permission blocked | Chrome address bar lock icon, Allow microphone, reload |
| Retailer says DNC after your test | Test added them to the DNC list | `reset_ops.py --yes` (server stopped) |
| Port 8000 busy | Another process | `--port 8001` and use `--base http://localhost:8001` |
