# D4. Roadmap to scale to 5 lakh outlets called in a day

Every figure below is derived from stated assumptions, so it can be recomputed when real numbers arrive. Prototype-measured and dataset-derived inputs are marked.

## 1. Capacity maths (Little's law: concurrency = arrival rate x handle time)

| Input | Value | Source |
|---|---|---|
| Outlets to reach | 5,00,000 | brief |
| Attempts per outlet (retries for no-answer/busy) | 1.5 | assumption |
| Connect rate | 55% | assumption |
| Handle time, connected call | 3.0 min | assumption (a 9-10 turn order call) |
| Handle time, unanswered attempt | 0.5 min | assumption |
| Calling window | 10:00-19:00 retailer-preferred windows | dataset |

| Derived | Calculation | Result |
|---|---|---|
| Attempts/day | 5,00,000 x 1.5 | **7,50,000** |
| Connected calls/day | 7,50,000 x 55% | **4,12,500** |
| Unanswered attempts/day | 7,50,000 - 4,12,500 | 3,37,500 |
| Call minutes/day | 4,12,500 x 3 + 3,37,500 x 0.5 | 14,06,250 min |
| **Call-hours/day** | 14,06,250 / 60 | **about 23,400** |
| Average concurrency over 10 h | 23,400 / 10 | about 2,340 |

**Peak is not average.** Retailers state a preferred calling window. The dataset (100 retailers) splits 40% 17:00-19:00, 29% 12:00-14:00, 19% 15:00-17:00, 12% 10:00-12:00. Assuming the 5 lakh share the same mix and calls land inside each window:

| Window | Share | Call minutes | Concurrent calls (minutes / 120) |
|---|---|---|---|
| 10:00-12:00 | 12% | 1,68,750 | about 1,410 |
| 12:00-14:00 | 29% | 4,07,810 | about 3,400 |
| 15:00-17:00 | 19% | 2,67,190 | about 2,230 |
| **17:00-19:00** | **40%** | **5,62,500** | **about 4,690** |

So **plan for about 4,700 concurrent calls at the evening peak, about 6,100 with 30% headroom**, roughly 2x the 2,340 average. Spreading the campaign over several days or offering windows via callbacks cuts the peak sharply: it is the cheapest scaling lever.

## 2. Where each component bottlenecks, and the fix

| Component | Prototype | At 6,100 concurrent calls | Action |
|---|---|---|---|
| Call workers | One FastAPI process, in-memory call state | Stateless call workers, ~50-100 calls each (async I/O), autoscaled; session state in Redis so a worker can die without losing the call | Containerise, Kubernetes/ECS autoscaling on concurrent calls |
| Telephony | Browser | SIP trunks / CPaaS with enough channels and DLT-compliant caller ID | Multi-vendor trunk, per-vendor concurrency caps |
| STT / TTS | Sarvam, one key | Streaming (not request/response), enterprise rate limits, regional endpoints | Negotiate capacity; cache fixed phrases (greetings, closers) as pre-rendered audio |
| LLM | Free-tier Gemini, 10 req/min | Measured: **about 2.6 model requests per turn** and a ~3,500-character system prompt resent each time. At 6,100 calls this is tens of thousands of requests per minute | Paid tier with quota, prompt caching, shorter prompt, let the model batch tool calls, route simple turns to a smaller model |
| PostgreSQL | One shared connection | Reads are cached reference data; writes are orders, tasks, events, transcripts | Managed PostgreSQL, connection pool, read replica, partition `events` by day, move raw events to object storage + warehouse |
| Distributor stock | Workbook snapshot | Live API per distributor | Poll/stream into `distributor_inventory` with `last_updated`; fail safe to "subject to confirmation" when stale |
| OMS | Mock | Real OMS with idempotency key | Outbox already retries safely; add queue (SQS/Kafka) and a backlog alert |
| Scheduler | `build_call_list` | A campaign scheduler that paces dialling to the concurrency budget | Priority score x window x retry rules, with per-distributor contact-frequency limits |
| Observability | Events in PostgreSQL | Events + metrics at volume | OpenTelemetry; alerts on provider failure rate, outbox backlog, p95 latency |

## 3. Cost per call (parametric model: replace the placeholder unit prices with vendor quotes)

Cost per **connected** call = telephony + STT + TTS + LLM + infrastructure.

| Item | Driver | Assumed unit price (**placeholder, verify**) | Per connected call |
|---|---|---|---|
| Telephony | 3.0 min | Rs 0.60/min | Rs 1.80 |
| STT | ~1.35 min of retailer audio (45% of call) | Rs 0.50/min | Rs 0.68 |
| TTS | 10 agent turns x ~120 chars = 1,200 chars | Rs 1.50 per 1,000 chars | Rs 1.80 |
| LLM | 10 turns x 2.6 requests = 26 requests; ~2,200 input tokens each = ~57,000 in; ~1,600 out | Rs 8 per M in, Rs 33 per M out | Rs 0.51 |
| Infrastructure (compute, DB, observability) | | allowance | Rs 0.20 |
| **Total** | | | **about Rs 5.0** |

Unanswered attempt: about 0.5 min telephony = Rs 0.30.

| Daily total at 5 lakh outlets | Calculation | |
|---|---|---|
| Connected calls | 4,12,500 x Rs 5.0 | Rs 20.6 lakh |
| Unanswered attempts | 3,37,500 x Rs 0.30 | Rs 1.0 lakh |
| **Per day** | | **about Rs 21.6 lakh** (about Rs 4.3 per outlet attempted) |
| **Cost per order** at 25% conversion of connected calls | Rs 5.0 / 0.25 | **about Rs 20 per order** (Rs 40 at 12.5%) |

Sensitivity: telephony and TTS are about 70% of the cost, so (a) pre-rendered audio for fixed phrases, (b) shorter agent turns and (c) negotiated per-second telephony move cost more than any LLM change. Doubling LLM price adds about Rs 0.5 per call. Conversion rate moves cost per order more than any unit price does.

## 4. Phased scale-up

| Phase | Scale | What changes | Exit gate |
|---|---|---|---|
| **P0 Pilot** | 200-500 consenting outlets, 5-10 concurrent | Real telephony behind `CallTransport`, paid LLM/STT/TTS tiers, managed PostgreSQL, real OMS sandbox | 4 weeks; A/B vs human calls; DNC and consent audit clean |
| **P1 Region** | ~25,000 outlets/day, ~300 concurrent | Stateless workers + Redis, live stock for pilot distributors, campaign scheduler, dashboards and alerts | Conversion and cost per order at or above plan; zero stock-violating or unconfirmed orders |
| **P2 Multi-region** | 1-2 lakh/day | Multi-vendor telephony, regional speech endpoints, human-callback desk integrated, language QA by native speakers | p95 turn latency under target; escalation SLA met |
| **P3 National** | 5 lakh/day, ~6,100 peak | Multi-AZ, autoscaling on concurrent calls, spread campaign across windows, cost optimisation (cached audio, prompt caching, model routing) | Unit economics at plan; resilience drills passed at peak |

Key risks: telephony capacity and caller-ID reputation, LLM rate limits at peak, regulatory compliance (consent, recording, DND/TRAI-style rules to verify before any real calling), language quality in the long tail, and distributor stock freshness.
