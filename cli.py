"""Command-line interface.

  python cli.py plan                 # ranked call plan (who / when / why)
  python cli.py insights R003        # recommendation engine output for a retailer
  python cli.py call R003            # text-mode call: you play the retailer
  python cli.py call R003 --model gemini-3.1-pro-preview

During a text call:  type the retailer's reply.  Special inputs:
  /silence          retailer says nothing
  /lowconf <text>   send <text> with low ASR confidence (0.3)
  /hangup           retailer hangs up
  /state            print cart + events
"""
from __future__ import annotations

import argparse
import json
import sys

from app import config
from app.agent.session import CallSession
from app.call_planner import CallPlanner
from app.crm import CRM
from app.data_store import get_store
from app.recommender import Recommender


def cmd_plan(args):
    store, crm = get_store(), CRM()
    plan = CallPlanner(store, crm).plan(limit=args.limit)
    print(f"{'#':>3} {'ID':5} {'Retailer':28} {'City':12} {'Lang':9} {'Score':>5}  {'Window':11} Reason")
    for i, c in enumerate(plan["calls"], 1):
        print(f"{i:>3} {c['retailer_id']:5} {c['retailer_name'][:28]:28} {c['city'][:12]:12} {c['language'][:9]:9} "
              f"{c['priority_score']:>5}  {c['slot']:11} {c['reason']}")
    print(f"\nExcluded: {len(plan['excluded'])}")
    for x in plan["excluded"]:
        print(f"  {x['retailer_id']} {x['retailer_name']} - {x['reason']}")


def cmd_insights(args):
    store = get_store()
    rec = Recommender(store)
    r = store.retailer(args.retailer_id)
    print(json.dumps({
        "retailer": r.__dict__,
        "replenishment": rec.replenishment(r.retailer_id, top_n=10),
        "cross_sell": rec.cross_sell(r.retailer_id, top_n=3),
    }, indent=2, ensure_ascii=False, default=str))


def _print_trace(kind: str, info: dict) -> None:
    """Live progress for --trace: every LLM round trip and tool call as it happens."""
    if kind == "llm_request":
        print(f"   … asking {info['model']}", flush=True)
    elif kind == "llm_response":
        print(f"   ✓ reply in {info['latency_s']}s (finish={info['finish_reason']}, "
              f"tool_calls={info['tool_calls']})", flush=True)
    elif kind == "tool":
        print(f"   · {info['tool']}({json.dumps(info['input'], ensure_ascii=False)})"
              f"{' ERROR' if info['is_error'] else ''}", flush=True)


def cmd_call(args):
    store, crm = get_store(), CRM()
    r = store.retailer(args.retailer_id)
    if r.do_not_call and not args.override_dnc:
        sys.exit(f"{r.name} is flagged Do-Not-Call. Use --override-dnc for a demo.")
    s = CallSession(store, crm, r, model=args.model)
    print(f"--- {s.call_id}: calling {r.name} ({r.city}) in {s.language} using {s.model} ---\n")
    if args.trace:
        s.on_event = _print_trace
    st = s.start()
    print(f"AGENT [{st['language']}]: {st['reply']}\n")
    while not s.ended:
        try:
            text = input("RETAILER> ").strip()
        except (EOFError, KeyboardInterrupt):
            text = "/hangup"
        conf = None
        if text == "/hangup":
            st = s.hang_up()
            break
        if text == "/state":
            print(json.dumps({"cart": s.orders.cart(), "events": crm.for_call(s.call_id)}, indent=2,
                             ensure_ascii=False))
            continue
        if text == "/silence":
            text = "[SILENCE]"
        if text.startswith("/lowconf "):
            text, conf = text[len("/lowconf "):], 0.3
        st = s.respond(text, conf)
        print(f"\nAGENT [{st['language']}]: {st['reply']}\n")
    print(f"--- call ended: outcome={s.outcome} ---")
    if s.orders.draft.order_record:
        print(json.dumps(s.orders.draft.order_record, indent=2, ensure_ascii=False))
    for e in crm.for_call(s.call_id):
        print("EVENT:", json.dumps(e, ensure_ascii=False))
    print(f"Call log: {config.OUTPUT_DIR / 'calls' / (s.call_id + '.json')}")


def main():
    ap = argparse.ArgumentParser(description="Marico AI telecalling agent - CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan"); p.add_argument("--limit", type=int, default=30); p.set_defaults(fn=cmd_plan)
    p = sub.add_parser("insights"); p.add_argument("retailer_id"); p.set_defaults(fn=cmd_insights)
    p = sub.add_parser("call"); p.add_argument("retailer_id")
    p.add_argument("--model", default=None); p.add_argument("--override-dnc", action="store_true")
    p.add_argument("--trace", action="store_true", help="print each LLM request and tool call live")
    p.set_defaults(fn=cmd_call)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
