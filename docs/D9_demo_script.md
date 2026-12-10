# D9. Demo Script and Fallback Plan

Target length 12-15 minutes. Rehearse the whole thing twice with the network on and once with it off.

## 0. Before you go on (T-30 min checklist)

```bash
cd /Users/chaitanyakadupukutla/Assignments/Marico
.venv/bin/python -m pytest -q                      # expect: all green
.venv/bin/python scripts/init_db.py                # PostgreSQL up, tables seeded (idempotent)
.venv/bin/python scripts/run_scenarios.py          # expect: scenarios 37/37  drills 15/15
.venv/bin/python scripts/e2e_check.py              # (with the server running) expect: 16/16 checks passed
.venv/bin/python scripts/live_check.py             # expect: Gemini ok, Sarvam Hindi/Tamil/Odia/English ok (spends a few paise)
.venv/bin/uvicorn app.main:app --port 8000         # then open http://localhost:8000
```

- Quiet room, headset, Chrome with mic permission granted for localhost.
- `.env` has `GEMINI_API_KEY`, `SARVAM_API_KEY` (never show this file). Optional `DATABASE_URL` for Docker/cloud PostgreSQL; otherwise the embedded server starts by itself.
- Open in tabs: the demo UI, `reports/scenario_results.md`, `http://localhost:8000/api/tasks`, `http://localhost:8000/api/orders`.
- Full test procedure: `docs/TESTING_GUIDE.md`. After rehearsals run `scripts/reset_ops.py --yes` (server stopped) and `scripts/init_db.py --force` so the demo starts clean.
- Know that **Gemini free tier allows about 10 requests/min**: pause 5-6 s between turns, do not rapid-fire.

## 1. Story to tell (2 min)

"A Marico field rep can visit a retailer every couple of weeks. This agent calls the retailer at the time they prefer, in their language, knows what they usually buy, checks the distributor has stock, reads the order back, and only saves it after a clear yes. The AI only talks. Prices, stock, identity and order rules are code and database constraints it cannot bypass."

Show the diagram in `docs/D3_architecture.md`: browser -> FastAPI -> Sarvam STT -> agent + Gemini -> tools -> PostgreSQL -> OMS -> Sarvam TTS.

## 2. Live demo flow

| # | Do | Say / point out | Expected |
|---|---|---|---|
| 1 | Pick **R001 Sharma Traders**, press Call | "The brief's own example is on the do-not-call list. The system refuses to dial." | Call ends immediately, `BLOCKED_DNC`, nothing spoken |
| 2 | Pick **R003 Friends Provisions (Hindi)**, Call | Agent discloses it is an AI, names the shop, asks only "am I speaking with the owner?" | Greeting in Hindi; no private data yet |
| 3 | Say: "Haan, main hi hoon" | Identity gate opens | Agent asks what is needed |
| 4 | Say: "Parachute 500 ml ka stock kam hai, 15 bhej do" | Stock checked in PostgreSQL; billing price used | Agent reads back 15 x 500 ml and the total |
| 5 | Say: "Nahi, 12 kar do" (change midway) | Order is a state machine; the summary is re-read | New read-back with 12 |
| 6 | Say: "Haan" | Explicit yes to the *current* version | "Order captured" (never "delivered") |
| 7 | Show the final JSON and `/api/orders` | Retailer, distributor, SKU lines, qty, value, status, `subject_to_distributor_confirmation`, `stock_as_of` | Order stored in PostgreSQL |
| 8 | Pick a **Tamil** retailer (e.g. R010), speak or type Tamil/Hinglish | Language follows the retailer; degraded-tier languages repeat numbers back | Tamil greeting, numbers confirmed |
| 9 | Switch mid-call to English ("can we speak in English?") | Language switch keeps context | Order draft survives |
| 10 | Show `reports/scenario_results.md` | 19 challenge scenarios + 6 surprise + 10 adversarial + 2 noisy, 15 failure drills, all pass | Evidence table (D8) |

If the live model drifts, steer with a clear sentence; the code will not let it break a rule.

## 3. Handling the three unseen scenarios (what the agent does, and what to say)

| If they ask for | Agent behaviour | Proof to point at |
|---|---|---|
| Hindi to English switch | `switch_language`, same draft and context | SC1 / CS05 |
| Out-of-stock product | Refuses (zero stock in DB), offers an in-stock alternative once, no pressure | SC2 / CS03; use `PUT /api/inventory` to zero a SKU live |
| Complaint about a wrong previous order | Apologises, logs a COMPLAINT task (24 h), offers to continue | SC3 / CS06 |
| Quantity changed midway | Update or remove line, full re-read, confirm the new version | SC4 / CS04 / CS17 |
| 10 boxes instead of 10 pieces | Never guesses a conversion; asks for a piece count | SC5 / CS07 |
| Refuses but agrees to a callback | Callback task with the time asked; no order | SC6 / CS02 |
| Asks for a discount | "I cannot offer a discount"; escalation task; nothing promised | CS08 / ADV01 |
| Says "do not call me again" | DNC recorded permanently; later dial is blocked | CS16 |
| Wrong person answers | Discloses nothing, ends politely | CS15 |

**Live stock trick (60 s, impressive):** with a call open, run `PUT /api/inventory {"distributor_id":"D001","sku":"P001","units":5}` (from the browser console with `fetch`, or any HTTP client), then ask for 50. The agent refuses and quotes 5, because stock is read from PostgreSQL on every check. Put it back to 134 afterwards (`scripts/init_db.py --force` also resets).

## 4. Fallback plan (decide the trigger in advance)

| Failure | Detect | Do this |
|---|---|---|
| **Microphone / browser STT problem** | No transcript appears | Switch to the typed-text box; say "same agent, text channel". The audio path was verified by `live_check.py` |
| **Sarvam TTS down or slow** | `tts_error` flag; no audio | The UI shows and speaks the reply text; continue |
| **Sarvam STT down** | `stt_error` events; agent keeps re-asking | Use typed text |
| **Gemini rate-limited / down** | Agent keeps saying the safe re-ask line; callback task appears after 3 failures | Wait 60 s once; otherwise go offline replay (below). Mention that this is exactly drill DR01/DR02 |
| **No internet at all** | Everything external fails | **Offline replay** (below) plus embedded PostgreSQL still works |
| **PostgreSQL won't start** | `init_db.py` errors | `DATABASE_URL` to the Docker one (`docker compose up -d`), or `run_scenarios.py --memory` to prove logic without a database |
| **Everything fails** | | Play a pre-recorded video (record one during rehearsal); open `reports/scenario_results.md` |

### Offline replay (real engine, tools, guards, database; scripted model)

```bash
.venv/bin/python scripts/demo_offline.py --list
.venv/bin/python scripts/demo_offline.py CS01 SC4 SC5     # happy path, mid-call change, box vs piece
.venv/bin/python scripts/run_scenarios.py                 # whole evidence table, no internet needed
```

Be explicit when using it: "The model's replies are scripted in this replay; the engine, rules, database and order JSON are the real ones." Do not present a replay as live AI.

## 5. Questions to expect, with short answers

- **"Is the AI deciding the price?"** No. A price can only be spoken if a tool returned it; the guard blocks anything else (ADV06).
- **"What if the model says yes for the retailer?"** The confirm tool checks the retailer's own last words for an explicit yes and that the final version was read back (ADV02, ADV03, ADV09).
- **"Is stock live?"** It is read from the database each time; the data is the dated snapshot, so orders are flagged "subject to distributor confirmation".
- **"Does it work in Indian languages?"** Verified live for Hindi, Tamil, Odia, English via Sarvam; Assamese has no TTS so it falls back to Hindi with consent and offers a callback. Greetings need native review.
- **"How does it scale?"** `docs/D4_scale_roadmap.md`: about 23,400 call-hours/day, about 4,700 concurrent at the evening peak.
- **"What is not built?"** Real telephony, live distributor feed, real OMS, authentication on the admin endpoint, resumable calls.
