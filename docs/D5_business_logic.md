# D5. Business Logic: how the agent decides

Each rule is implemented in code (file shown) and covered by tests and scenarios. Numbers marked **default** are tunable and await business sign-off.

## 1. When to call a retailer (`app/core/eligibility.py`)

A retailer is callable only if **every** gate passes, checked in this order:

1. Known retailer (unknown ids are treated as do-not-call: fail closed).
2. Not on DNC: either the workbook flag or the live `suppression` table (a retailer who says "do not call again" is added permanently and survives restarts).
3. Not suppressed after a refusal (**default** 7 days).
4. Inside the retailer's own preferred calling window (start inclusive, end exclusive).
5. Not already contacted today (completed or refused).
6. Under the contact-frequency limits (**default** 2 attempts/day, 4/week).
7. Retry spacing: after no-answer or busy, wait (**default** 60 min); a dropped call becomes a callback task instead of a blind redial.

The daily list is available at `GET /api/campaign/call-list?at=<time>`; it reads the real call history from PostgreSQL (`calls` table), so a retailer already contacted today, or retried too soon, disappears from the list.

**Who first.** Among callable retailers, rank by
`score = typical_order_value x min(days since most recent order / purchase cycle, 2)`
(overdue ratio capped at 2 so one lapsed outlet cannot crowd out everything).

*Worked example, 9 Dec 2026, 17:30:* 39 of 100 retailers are callable (3 DNC, the rest outside their window). The top five are R011 (score 32,898), R062 (29,192), R074 (21,844), R032 (14,410), R042 (12,616). R003 (window 15:00-17:00) is correctly not callable at 17:30; its score would be 4,813 x min(7/12, 2) = 2,808.

## 2. What to recommend (`app/core/recommend.py`)

For the verified retailer, from purchase history:

- A SKU is **due** when days since last order / purchase cycle is at least **0.75**.
- Drop anything with **zero distributor stock** (checked live in PostgreSQL for the retailer's mapped distributor).
- Rank **preferred brands first**, then most overdue.
- Offer at most five.

*Worked example, R003 (Friends Provisions, cycle 12 days, prefers Parachute and Nihar):* P001 Parachute 500 ml (22 days, stock 134), P018 Nihar 500 ml (21 days), P017 Nihar 200 ml (15 days), then P009 and P010 Saffola Oats (38 and 33 days, not preferred brands, so ranked after).

## 3. How much to recommend

`suggested qty = round-half-up((last order qty + average monthly qty) / 2)`, at least 1, **never above available stock**. If the retailer says a number, **their number wins**; the code only checks it against stock, minimum order quantity and unit. R003's P001: last/avg blend gives 9.

Hard stops in `app/core/order.py`: positive integer quantity; unit must be a piece or the SKU's own selling unit (**"box", "carton", "dozen" are rejected until the retailer gives a piece count; the agent never guesses a conversion**); quantity above stock is refused with the available number; a second line for the same SKU is an update, not a duplicate; value = billing price x quantity (MRP is reference only).

## 4. When to cross-sell

- **Only after the main order has at least one line**, and **at most once per call**.
- Candidate comes from the retailer's `Cross_Sell_Opportunity` (Saffola Gold replenishment, Parachute 200 ml to 500 ml trade-up, Livon/Set Wet personal care, Saffola Oats). 23 of 100 retailers have "No clear opportunity", for them the agent stays silent.
- Prefer a SKU the retailer already buys; skip anything already in the order or out of stock.
- **A refusal drops it permanently for the call** (scenario CS14 checks this).

*Example:* R003 ordering Parachute 500 ml is offered Set Wet Hair Gel (P014, stock 41, suggested qty 17).

## 5. When to escalate to a human (`app/agent/tools.py`, `engine.py`)

| Trigger | What the agent does | Record |
|---|---|---|
| Retailer asks for a person | Offers a callback, does not obstruct | ESCALATION task, due in 4 h |
| Discount demand (no authority to give one) | Says it cannot offer a discount; offers a representative | ESCALATION task |
| Complaint (e.g. wrong quantity last time) | Acknowledges, does not argue | COMPLAINT task, due in 24 h |
| Three unclear speech turns in a row | Ends politely, human follows up | ESCALATION task |
| Model/provider failing repeatedly (3 in a row) | Safe re-ask line | CALLBACK task |
| Caller hangs up mid-order | Draft cancelled, nothing committed | CALLBACK task ("call dropped mid-order") |
| Language with no voice support (Assamese) | Speaks Hindi with consent, offers a callback | language_fallback event |

Non-order outcomes **never create an order**: busy/callback (CS02), complaint (CS06), human request (CS10), not interested (CS09), do not call (CS16), market insight (CS19). Wrong person (CS15) discloses nothing.

## 6. Guardrails that always apply

AI disclosure in the greeting; only a tool-returned price may be spoken; no discount, scheme, reservation or delivery promise; "captured", never "delivered"; the order is read back in full and needs an explicit yes after any change; low-confidence speech is re-asked, never guessed.
