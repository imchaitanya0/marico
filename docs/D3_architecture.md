# D3. Product and Technology Architecture

**One line:** a voice agent where the LLM only talks and ordinary code decides. The model proposes `{say}` or `{tool}`; every price, stock number, identity check and order commit is enforced by deterministic Python and PostgreSQL constraints.

## 1. Architecture

```mermaid
flowchart LR
  R(["Retailer<br/>(browser mic/speaker today,<br/>phone line in production)"]) <--> T["CallTransport<br/>BrowserTransport (built)<br/>TelephonyTransport (seam)"]
  T --> API["FastAPI<br/>/api/calls/..."] --> SVC["CallService<br/>one call = STT -> Agent -> TTS"]
  SVC <-->|audio / text| STT["Sarvam STT (saaras:v4)"]
  SVC <-->|reply text / audio| TTS["Sarvam TTS (bulbul:v3)"]
  SVC --> AG["Agent engine<br/>JSON action loop"]
  AG <-->|prompt + chat| LLM["Gemini (gemini-3.5-flash-lite)<br/>behind LLMClient adapter"]
  AG --> G["Guards<br/>no invented price, discount,<br/>reservation, delivery promise"]
  AG --> TL["Tool layer<br/>the only door to data and orders"]
  TL --> CORE["Deterministic core<br/>identity gate | catalogue | recommend<br/>order state machine | tasks | eligibility"]
  CORE <--> PG[("PostgreSQL<br/>reference data, live stock, orders,<br/>tasks, DNC, calls, transcripts, events")]
  CORE --> OB["Outbox (idempotent)"] --> OMS["OMS<br/>MockOMS today"]
```

## 2. Components and technology choices

| Layer | Choice | Why | Swap path |
|---|---|---|---|
| **Voice interface** | Browser mic/speaker over HTTP; `CallTransport` interface | Real outbound calling needs consented numbers, recording consent and DNC compliance, so it is simulated | `TelephonyTransport` (SIP/PSTN, e.g. a CPaaS) with no change to the agent |
| **Speech-to-text** | Sarvam `saaras:v4`, returns text + confidence | Indian-language coverage (Hindi, Tamil, Telugu, Gujarati, Marathi, Kannada, Malayalam, Bengali, Odia, Assamese, English); verified live | `STT` interface; any provider |
| **Text-to-speech** | Sarvam `bulbul:v3` | Same coverage except Assamese (no TTS: Hindi fallback with consent + callback offer) | `TTS` interface |
| **Language model** | Gemini `gemini-3.5-flash-lite` (free tier) with fallback list and a 10 requests/min cap | No Anthropic API key available; the adapter makes the model a config choice | `LLMClient` interface; a Claude adapter is a one-file change |
| **Conversation logic** | Agent engine: model returns one JSON object per step (`say` or `tool`); max 6 steps/turn; malformed output repaired once then safe fallback; call state and conversation state are separate state machines | Keeps the model on a short leash and testable with a scripted model | |
| **Recommendation engine** | `core/recommend.py`: overdue + in-stock + preferred-brand-first, quantity from last/average order capped at stock, one cross-sell max | Explainable; a retailer's stated number always wins | Can add ML ranking later behind the same function |
| **Data integration** | PostgreSQL via `psycopg`; stock read from `distributor_inventory` on every check; orders submitted through an idempotent outbox to an `OMSClient` | Real constraints (no negative stock, unique idempotency key, foreign keys) back up the Python rules | Live distributor API writes to / replaces the stock table; real OMS replaces `MockOMS` |
| **API** | FastAPI: call endpoints plus read endpoints for orders, tasks, call history, stock | | |
| **Observability** | Structured events (`llm_call`, `turn`, `tool_call`, `stt_call`, `tts_call`, ...) with provider and `latency_ms`, stored in `events` | Metrics for latency p50/p95, error rates, conversion, escalation | OpenTelemetry export |

## 3. How a turn works

1. Audio goes to STT. Confidence below 0.6 means "ask again", never act on it. Three unclear turns in a row escalate to a human.
2. The agent sends the chat history and system prompt to Gemini. Gemini answers with a tool call or something to say.
3. A tool call runs in the tool layer. Every tool refuses to work until the identity gate says VERIFIED, and every result is recorded as "grounded" data.
4. A spoken reply is checked by the guards (any price must have come from a tool; no discount, reservation or delivery promise). A bad reply is sent back to the model for a rewrite, then falls back to a safe line.
5. Sarvam TTS speaks it. If TTS fails the text still reaches the UI.

## 4. Safety properties enforced in code (proved by 37 scenarios and 15 failure drills)

- No order above stock (checked at add and again at confirm, against the database).
- No order without: verified identity, a read-back of the final version, an explicit yes in the retailer's own words, a unique confirmation key.
- Box vs piece is never guessed; ambiguous SKU forces a clarifying question; vague quantity forces a number.
- Wrong person: nothing about the shop is disclosed. DNC retailers are never dialled.
- A call that ends mid-order cancels the draft; nothing partial is committed.
- Stock is a dated snapshot, so orders carry `subject_to_distributor_confirmation` and `stock_as_of`, and the agent never says "reserved" or "delivered".

## 5. Honest limits

Calls are simulated in a browser; stock is the workbook snapshot until a feed writes to the table; the scenario suite uses a scripted model (it proves the safety net and flow, not live-LLM naturalness); greetings in nine languages and the language-quality tiers need native-speaker review.

Deeper detail: `SYSTEM_OVERVIEW.md`, `architecture.md`.
