# D7. Future Roadmap: prototype to production

## 1. What exists vs what production needs

| Area | Prototype today | Production requirement | Effort |
|---|---|---|---|
| Telephony | Browser simulation (`BrowserTransport`) | SIP/PSTN via CPaaS behind `CallTransport`; caller-ID, DLT registration, recording with consent, barge-in | L |
| Speech | Sarvam request/response STT/TTS | Streaming STT and TTS, enterprise quota, regional endpoints, pre-rendered audio for fixed phrases | M |
| LLM | Gemini free tier, 10 req/min, scripted-model tests | Paid tier with SLA, prompt caching, model routing, live-LLM evaluation set with native-speaker scoring | M |
| Stock | Workbook snapshot loaded to PostgreSQL | Live distributor feed writing to `distributor_inventory`; stale = "subject to confirmation" (already built) | M |
| OMS | `MockOMS` behind `OMSClient` | Real OMS integration, status callbacks, reconciliation job (outbox and idempotency already built) | M |
| Database | PostgreSQL, one connection | Managed PostgreSQL, pooling, replicas, migrations (Alembic), backups and PITR, `events` partitioning | M |
| Session state | In memory | Redis; resumable calls | M |
| Scheduling | `build_call_list` function | Campaign scheduler: pacing to concurrency, per-distributor limits, retries, callback desk | M |
| Human handoff | Tasks in the `tasks` table | Work queue UI for reps, SLA timers (4 h escalation, 24 h complaint already encoded), warm transfer | M |
| Security and compliance | Secrets in `.env`, no auth on API | Secrets manager, authn/authz (the stock `PUT` endpoint must be locked down), PII minimisation, retention policy, consent registry, audit log, TRAI/DND rules reviewed by legal | L |
| Language quality | Greetings and tiers provisional | Native-speaker review of all nine greetings and prompts; per-language accuracy targets | M |
| Observability | Events in PostgreSQL | OpenTelemetry, dashboards, alerts (provider failure rate, outbox backlog, p95 latency) | S |
| Testing | 37 scenarios + 15 drills on a scripted model | Add live-model regression suite, load tests to 6,000 concurrent, chaos drills at peak | M |

## 2. Phased plan

| Phase | Weeks | Deliverable | Gate to continue |
|---|---|---|---|
| **0. Harden** | 0-4 | Auth on API, migrations, connection pool, secrets manager, live-LLM evaluation set, native-speaker language review, legal review of calling rules | Security review passed; language QA signed off |
| **1. Pilot** | 4-12 | Real telephony for 200-500 consenting outlets, real OMS sandbox, live stock for 2 distributors, rep work-queue; A/B vs human and a no-call holdout (D6 section 4) | Zero guardrail violations; positive incremental lift; complaint/DNC rate acceptable |
| **2. Regional** | 12-24 | Scheduler with pacing, Redis session state, autoscaling, 25,000 outlets/day, dashboards and alerts, more languages | Cost per order at plan; escalation SLA met |
| **3. Scale** | 24-40 | 5 lakh/day capacity (about 6,100 peak concurrent), multi-vendor telephony, multi-AZ, cost optimisation | Peak load test and resilience drills pass |
| **4. Expand** | 40+ | Live inventory-aware upsell, ML recommendation ranking, price/scheme engine with approvals, WhatsApp follow-up, other markets | Business case per market |

## 3. Risk register

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Regulatory: automated calling, consent, recording | Medium | Severe | Consent-only pilot, DNC registry check at dial time (built), AI disclosure (built), legal sign-off before P1 |
| Hallucinated price, stock, discount | Medium | High | Already blocked in code (guards + tools); keep live regression set |
| Wrong or lost order | Low | High | Read-back + explicit yes + idempotent outbox + DB constraints (built); reconciliation with OMS |
| Stale stock leads to unfulfillable orders | High | Medium | Dated snapshot flagged on every order (built); live feed in P1 |
| LLM or speech provider outage or rate limits | Medium | Medium | Adapters, fallback models, safe re-ask and callback task (built); multi-vendor in P2 |
| Language quality in the long tail | High | Medium | Native review, tiered capability table, Hindi fallback with consent, human callback |
| Retailers dislike an AI caller | Medium | Medium | Short calls, easy opt-out, human on request (built), measure complaint rate |
| Cost overrun at scale | Medium | Medium | D4 cost model; pre-rendered audio, prompt caching, model routing |
| Data privacy / PII leakage | Low | High | Identity gate before any retailer data (built), no data to wrong person (built), retention limits, access control |
| Latency hurts conversation feel | Medium | Medium | Streaming speech, targets: STT final under 0.8 s, LLM first token under 1.0 s, TTS start under 0.5 s |
