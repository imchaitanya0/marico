# Marico AI Telecalling: submission documents

| # | Deliverable | File |
|---|---|---|
| D1 | Working voice prototype | run `uvicorn app.main:app` (see D9 section 0); code in `app/` |
| D2 | Structured order record | `GET /api/orders`; example in `reports/` and `scripts/demo_offline.py CS01` |
| D3 | Product and technology architecture | `D3_architecture.md` (deep dive: `../SYSTEM_OVERVIEW.md`) |
| D4 | Roadmap to scale to 5 lakh outlets/day | `D4_scale_roadmap.md` |
| D5 | Business logic | `D5_business_logic.md` |
| D6 | Business impact assessment | `D6_business_impact.md` |
| D7 | Future roadmap (prototype to production) | `D7_production_roadmap.md` |
| D8 | Scenario test evidence | `../reports/scenario_results.md` (regenerate: `scripts/run_scenarios.py`) |
| D9 | Demo script and fallback plan | `D9_demo_script.md` |

| - | How to test everything yourself | `TESTING_GUIDE.md` |
| - | Database explained from zero | `../DATABASE_GUIDE.md` |

All data is synthetic. Figures that depend on vendor prices or Marico actuals are marked as assumptions.
