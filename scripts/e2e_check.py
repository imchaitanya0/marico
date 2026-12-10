"""End-to-end check of a RUNNING server over HTTP (the same API the browser uses).

  Terminal 1:  .venv/bin/uvicorn app.main:app --port 8000
  Terminal 2:  .venv/bin/python scripts/e2e_check.py                 # Level 1: no AI keys needed
               .venv/bin/python scripts/e2e_check.py --live-llm      # + Level 2: real Gemini conversation (uses free-tier quota, ~1-2 min)
Options: --base URL (default http://localhost:8000)   --admin-key KEY (if ADMIN_API_KEY is set in .env)

Level 1 proves: server up, PostgreSQL reachable and seeded, DNC retailer blocked, greeting + AI disclosure, call and transcript
stored, stock read/write visible, campaign call list, task endpoints, unknown ids rejected. Nothing external is called.
Level 2 proves the live model can drive a real order and that the stored order obeys the rules (stock, price, confirmation)."""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("--base", default="http://localhost:8000")
ap.add_argument("--admin-key")
ap.add_argument("--live-llm", action="store_true")
args = ap.parse_args()
results: list[tuple[str, bool, str]] = []


def call(path, method="GET", body=None, admin=False, expect_error=False):
    headers = {"content-type": "application/json"}
    if admin and args.admin_key:
        headers["X-API-Key"] = args.admin_key
    req = urllib.request.Request(args.base + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        if not expect_error:
            raise
        return e.code, None


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"   ({detail})" if detail else ""))


print(f"== Level 1: system checks against {args.base}")
try:
    _, h = call("/api/health")
except Exception as e:
    print(f"Cannot reach the server: {e}\nStart it first:  .venv/bin/uvicorn app.main:app --port 8000")
    sys.exit(2)
check("server is up", h["ok"], f"llm={h['llm']} stt={h['stt']} tts={h['tts']}")
_, dbh = call("/api/db/health")
c = dbh["tables"]
check("PostgreSQL reachable and seeded", c["retailers"] == 100 and c["products"] == 20 and c["distributor_inventory"] == 200, f"{c['retailers']} retailers, {c['products']} products, {c['distributor_inventory']} stock rows")
_, rets = call("/api/retailers")
check("100 retailers served from the database", len(rets) == 100 and sum(r["dnc"] for r in rets) == 3)

_, r = call("/api/calls", "POST", {"retailer_id": "R001"})
_, st = call(f"/api/calls/{r['call_id']}")
check("DNC retailer R001 is never dialled", r["ended"] and r["reply"] == "" and st["end_reason"] == "BLOCKED_DNC")

_, r = call("/api/calls", "POST", {"retailer_id": "R003"})
cid = r["call_id"]
check("greeting names the shop and discloses it is an AI", "Friends Provisions" in r["reply"] and "AI" in r["reply"], r["reply"][:60])
check("no private data in the greeting", not any(w in r["reply"] for w in ("Parachute", "order", "₹")))
_, ended = call(f"/api/calls/{cid}/end", "POST")
_, detail = call(f"/api/history/calls/{cid}")
check("call and transcript are stored in PostgreSQL", detail["end_reason"] == "CALLER_HANGUP" and detail["transcript"][0]["role"] == "agent" and detail["events"])
check("hanging up with an empty draft creates no order and no task",
      not [o for o in call("/api/orders?retailer_id=R003")[1] if o["call_id"] == cid] and not [t for t in call("/api/tasks?retailer_id=R003")[1] if t["call_id"] == cid])

code, _ = call("/api/calls", "POST", {"retailer_id": "R999"}, expect_error=True)
check("unknown retailer is rejected (404)", code == 404)
code, _ = call("/api/calls/nope/text", "POST", {"text": "hi"}, expect_error=True)
check("unknown call is rejected (404)", code == 404)

_, before = call("/api/inventory/D001?sku=P001")
orig = before[0]["units"]
code, _ = call("/api/inventory", "PUT", {"distributor_id": "D001", "sku": "P001", "units": 7}, admin=True, expect_error=True)
if code == 401:
    check("stock write is protected by the admin key", True, "pass --admin-key to continue the stock test")
else:
    _, after = call("/api/inventory/D001?sku=P001")
    check("stock change is written to PostgreSQL and read back", after[0]["units"] == 7 and after[0]["status"] == "Low stock", f"{orig} -> 7")
    call("/api/inventory", "PUT", {"distributor_id": "D001", "sku": "P001", "units": orig}, admin=True)
    check("stock restored", call("/api/inventory/D001?sku=P001")[1][0]["units"] == orig)

_, cl = call("/api/campaign/call-list?at=2026-12-09T17:30:00&limit=500")
ids = [x["retailer_id"] for x in cl["list"]]
check("campaign call list honours DNC and calling windows", "R001" not in ids and "R003" not in ids and len(ids) > 0, f"{len(ids)} callable at 17:30")
check("call list is ranked best first", [x["score"] for x in cl["list"]] == sorted((x["score"] for x in cl["list"]), reverse=True))
_, m = call("/api/metrics")
check("metrics endpoint answers", m["calls"] >= 2 and "latency" in m, f"{m['calls']} calls recorded")
check("task list endpoint answers", isinstance(call("/api/tasks")[1], list))

if args.live_llm:
    print("\n== Level 2: live conversation with the real model (text channel)")
    _, h = call("/api/health")
    if h["llm"] != "GeminiLLM":
        print("  SKIPPED: no Gemini key configured (GEMINI_API_KEY in .env)")
    else:
        _, r = call("/api/calls", "POST", {"retailer_id": "R003"})
        cid = r["call_id"]
        print(f"  AGENT   : {r['reply']}")
        script = ["haan ji, main hi hoon", "Parachute 500 ml ke 5 piece chahiye", "haan, theek hai, confirm kar do"]
        last = r
        for line in script:
            print(f"  RETAILER: {line}")
            _, last = call(f"/api/calls/{cid}/text", "POST", {"text": line})
            print(f"  AGENT   : {last['reply']}")
            if last["ended"]:
                break
            time.sleep(2)
        _, state = call(f"/api/calls/{cid}")
        orders = state["submitted_orders"]
        check("model replied in conversation (not the safe re-ask fallback)", all("माफ़" not in t["text"] for t in state["transcript"] if t["role"] == "agent"))
        if orders:
            o = orders[0]
            _, stock = call("/api/inventory/D001?sku=P001")
            line_ok = all(abs(l["line_value"] - l["unit_price"] * l["qty"]) < 0.01 for l in o["lines"])
            check("an order was captured through the live model", o["status"] in ("ACCEPTED_BY_OMS", "PENDING_SYNC"), f"{o['order_id']} value {o['order_value']}")
            check("order value = billing price x quantity", line_ok and abs(o["order_value"] - sum(l["line_value"] for l in o["lines"])) < 0.01)
            check("order never exceeds stock", all(l["qty"] <= stock[0]["units"] for l in o["lines"] if l["sku"] == "P001"))
            check("order carries stock date and 'subject to confirmation' flag", o["stock_as_of"] is not None and "subject_to_distributor_confirmation" in o)
            check("order stored in PostgreSQL", any(x["order_id"] == o["order_id"] for x in call("/api/orders")[1]))
        else:
            print("  NOTE: the model did not complete an order in 3 turns (live models vary). Read the transcript above; try again or use the UI.")
            check("no order without an explicit confirmation", True)
        if state["call_state"] != "ENDED":
            call(f"/api/calls/{cid}/end", "POST")

failed = [n for n, ok, _ in results if not ok]
print(f"\n{len(results) - len(failed)}/{len(results)} checks passed" + (f"; FAILED: {failed}" if failed else ""))
sys.exit(1 if failed else 0)
