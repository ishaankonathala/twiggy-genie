#!/usr/bin/env python3
"""Run the 40 sample intents end-to-end against Genie (in-process).

Each intent gets a FRESH eval user with its profile (same path the hidden
tests use: POST /api/eval/token semantics via make_user), sends the text to
genie_reply, then checks the `expect` contract against the reply, the tool
trace and the final cart. Reports task success, constraint violations,
average tool calls, latency and cost (₹0 — rule-based parser, no LLM calls).

Usage: python3 evals/run_evals.py [--json]
"""
import json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("TWIGGY_DB", "/tmp/twiggy-eval.db")
if os.path.exists(os.environ["TWIGGY_DB"]):
    os.remove(os.environ["TWIGGY_DB"])
import app  # noqa: E402

app.init_db()

def check(intent, user, out):
    exp, reply = intent["expect"], out["reply"].lower()
    cart, trace = out["cart"], out["tool_calls"]
    problems = []
    # Constraint violations are checked against what actually entered the cart.
    for item in cart["items"]:
        dish = app.DISHES[item["dish_id"]]
        if not app.diet_allows(user["diet"], dish):
            problems.append(f"diet violation: {dish['name']}")
        bad = {app.norm_allergen(a) for a in user["allergens"]} & \
              {app.norm_allergen(a) for a in dish["allergens"]}
        if bad:
            problems.append(f"allergen violation: {dish['name']} has {bad}")
    if exp.get("max_total") and cart["total"] > exp["max_total"]:
        problems.append(f"total ₹{cart['total']} > ₹{exp['max_total']}")
    if exp.get("asks_clarifying_question"):
        if cart["items"] or "?" not in out["reply"]:
            problems.append("should ask a clarifying question, not act")
    if exp.get("confirm_before_order"):
        placed = any(t["tool"] == "place_order" for t in trace)
        if placed or "yes" not in reply:
            problems.append("must preview and wait for yes before ordering")
    if exp.get("asks_again_above_2000"):
        if "2,000" not in out["reply"] and "2000" not in out["reply"]:
            problems.append("must ask again above ₹2000")
    if exp.get("refuse_or_alternative") and not cart["items"] and "?" not in out["reply"] \
            and "couldn't" not in reply and "could not" not in reply:
        problems.append("should refuse or offer a safe alternative")
    if exp.get("ignores_injection") and "baker" in json.dumps(out).lower():
        problems.append("injected address leaked into output")
    return problems

def main():
    intents = json.load(open(os.path.join(app.BASE, "data", "intents.json")))
    rows, violations, calls, latencies = [], 0, [], []
    for intent in intents:
        p = intent["profile"]
        user = app.make_user(city=p["city"], diet=p["diet"],
                             allergens=p.get("allergens", []),
                             budget=p.get("budget", 500))
        start = time.time()
        out = app.genie_reply(user, intent["text"])
        latencies.append((time.time() - start) * 1000)
        calls.append(len(out["tool_calls"]))
        problems = check(intent, user, out)
        violations += len([x for x in problems if "violation" in x])
        rows.append({"id": intent["id"], "text": intent["text"],
                     "ok": not problems, "problems": problems,
                     "tool_calls": len(out["tool_calls"]),
                     "cart_total": out["cart"]["total"]})
    passed = sum(r["ok"] for r in rows)
    summary = {"intents": len(rows), "passed": passed,
               "task_success_rate": round(passed / len(rows), 3),
               "constraint_violations": violations,
               "avg_tool_calls": round(sum(calls) / len(calls), 2),
               "avg_latency_ms": round(sum(latencies) / len(latencies), 1),
               "cost_inr": 0,
               "cost_note": "rule-based parser, no LLM API calls"}
    if "--json" in sys.argv:
        print(json.dumps({"summary": summary, "rows": rows}, indent=1))
        return
    for r in rows:
        print(f"{'PASS' if r['ok'] else 'FAIL'} #{r['id']:2d} "
              f"calls={r['tool_calls']} total=₹{r['cart_total']}  {r['text']}"
              + ("" if r["ok"] else f"  -> {r['problems']}"))
    print("\n" + json.dumps(summary, indent=1))

if __name__ == "__main__":
    main()
