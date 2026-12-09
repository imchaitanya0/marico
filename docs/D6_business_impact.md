# D6. Business Impact Assessment

**Read this first.** The prototype has not been run on real retailers, so none of the figures below are measured results. The *baseline* facts come from the synthetic dataset; the *uplift* figures are **hypotheses with stated assumptions**, in three cases, to be confirmed by the pilot design in section 4. Replace the assumption cells with Marico actuals.

## 1. What the data says about the opportunity (from the 100 synthetic retailers)

- **83% of purchase-history rows (832 of 1,000) are already "due"** (at least 75% of the retailer's purchase cycle elapsed) at the snapshot date: re-order prompts have headroom.
- Every retailer buys **10 of the 20 SKUs (50% assortment penetration)**; 77 of 100 have a named cross-sell opportunity.
- Typical order value averages **Rs 6,336** (range Rs 1,212 to 17,615); average last-order line is about Rs 1,650.
- **40% of retailers want calls in one two-hour window (17:00-19:00)**, which is hard for a human team to cover and easy for a scalable agent.
- 70% of retailers prefer a non-Hindi language (Tamil 15%, Gujarati/Marathi/Telugu 10% each, plus five more). A multilingual agent removes the need to staff each language.
- **16 of 200 stock rows are zero and 43 are low**: validating stock before offering avoids promising what the distributor cannot ship.

## 2. Impact by dimension

| Dimension | Mechanism in the product | Metric | How to measure |
|---|---|---|---|
| **Retailer engagement** | Calls in the retailer's preferred window and language; personalised ("last time you took 12 of 500 ml"); respects DNC and refusals | Connect rate; call completion; DNC/complaint rate; retailer satisfaction | Events table (`call_ended`, `asr_low_confidence`), call tags |
| **Calling productivity** | One agent handles many concurrent calls; priority score orders the list; no idle time or language mismatch | Retailers reached per day; calls per human FTE freed | Scheduler output vs connected calls |
| **Order conversion** | Overdue-first recommendations, preferred brands, stock-checked offers, instant read-back | Orders per connected call | `orders` / `calls` |
| **Average order value** | One relevant cross-sell per call, quantity suggested from history | Order value per order; cross-sell acceptance | `order_lines`, cross-sell events |
| **Assortment penetration** | Cross-sell of SKUs the retailer does not yet buy (baseline 10 of 20 SKUs) | SKUs per retailer per month; each accepted new SKU = +5 points for that outlet | `purchase_history` over time |
| **Cost per order** | Marginal call cost of about Rs 5 vs a human telecaller minute rate (see D4 cost model) | Rs per order | Cost model / invoices |

## 3. Illustrative scenarios (assumption-driven; per 1,00,000 retailers reached in a month)

| Assumption | Conservative | Base | Optimistic |
|---|---|---|---|
| Connect rate | 45% | 55% | 65% |
| Orders per connected call | 12% | 20% | 30% |
| Share of orders with an accepted cross-sell | 10% | 20% | 30% |
| Average order value (Rs, from dataset typical value) | 6,300 | 6,300 | 6,300 |
| Value added by an accepted cross-sell (Rs) | 1,000 | 1,650 | 2,000 |

| Result | Conservative | Base | Optimistic |
|---|---|---|---|
| Connected calls | 45,000 | 55,000 | 65,000 |
| Orders | 5,400 | 11,000 | 19,500 |
| Order value (Rs lakh) | 340 | 693 | 1,229 |
| Cross-sell value (Rs lakh) | 5 | 36 | 117 |
| AI call cost (Rs lakh, at Rs 5/connected call) | 2.3 | 2.8 | 3.3 |
| **Cost per order (Rs)** | **42** | **25** | **17** |

Reading it: at the base case the AI cost is well under 1% of the order value it touches. The business case does **not** depend on the AI being cheap; it depends on **incremental** orders, which is why section 4 matters. The orders above are gross; only the lift over what the same outlets would have ordered anyway counts.

## 4. How to prove it (pilot design)

1. Pick 500 comparable consenting outlets; randomly split into AI-called, human-called and no-call holdout.
2. Measure over 4-6 weeks: orders per outlet, order value, SKUs per outlet, complaint and DNC rate, cost per order.
3. Impact = AI group minus holdout (true incremental lift), not AI group minus last month.
4. Guardrail metrics that must stay at zero: orders above stock, orders without explicit confirmation, calls to DNC retailers.

## 5. Risks to the impact case

Retailer acceptance of an AI caller; language quality in the long tail; stale distributor stock inflating promised orders (mitigated by "subject to distributor confirmation"); regulatory limits on automated calling; cannibalising orders that would have come through the distributor salesman anyway.

_Note: unanswered-attempt telephony (about Rs 0.30 each, D4) is not included in the Rs 5 per connected call used in section 3; it adds under 10
_Note: unanswered-attempt telephony (about Rs 0.30 each, see D4) is not included in the Rs 5 per connected call used in section 3; it adds under 10 percent at the base case._
