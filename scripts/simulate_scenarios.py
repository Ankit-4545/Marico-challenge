"""End-to-end scenario tests: the agent vs. an LLM-simulated retailer.

For every Call_Scenario in the workbook (CS01-CS19) and the six live "surprise"
scenarios, this script:
  1. picks a suitable retailer from the data (e.g. one whose distributor is out of
     stock on a SKU they buy),
  2. lets a second Gemini instance role-play that retailer with a scenario brief,
  3. runs the real agent end-to-end (same code path as the voice UI),
  4. grades the call with deterministic pass/fail checks on the resulting state
     (orders, CRM events, tool trace) and writes outputs/scenario_report.{json,md}.

Usage:
  python -m scripts.simulate_scenarios                # all scenarios
  python -m scripts.simulate_scenarios CS03 CS13 S5   # a subset
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from typing import Callable, Optional

import openai

from app import config
from app.agent.session import CallSession, get_client
from app.crm import CRM
from app.data_store import DataStore, get_store

MAX_TURNS = 14
HANGUP = "<HANGUP>"


# ------------------------------------------------------------------ helpers to pick data
def _eligible(store: DataStore):
    return [r for r in store.retailers.values() if not r.do_not_call]


def pick_with_history(store, sku: str, lang: str | None = "Hindi", min_stock: int = 20):
    for r in _eligible(store):
        if lang and r.language != lang:
            continue
        if any(h.sku_id == sku for h in store.purchase_history(r.retailer_id)) and \
                store.stock(r.distributor_id, sku).available >= min_stock:
            return r
    return _eligible(store)[0]


def pick_oos(store):
    """Retailer (Hindi preferred) whose distributor is out of stock on a SKU they buy."""
    for lang in ("Hindi", None):
        for r in _eligible(store):
            if lang and r.language != lang:
                continue
            for h in store.purchase_history(r.retailer_id):
                if store.stock(r.distributor_id, h.sku_id).available == 0:
                    return r, h.sku_id
    return _eligible(store)[0], "P012"


def pick_low_stock(store):
    for lang in ("Hindi", None):
        for r in _eligible(store):
            if lang and r.language != lang:
                continue
            for h in store.purchase_history(r.retailer_id):
                av = store.stock(r.distributor_id, h.sku_id).available
                if 3 <= av <= 15:
                    return r, h.sku_id, av
    r = _eligible(store)[0]
    return r, "P001", store.stock(r.distributor_id, "P001").available


def owner(r) -> str:
    return r.name.split()[0]


# ------------------------------------------------------------------ scenario definition
@dataclass
class Spec:
    sid: str
    name: str
    retailer_id: str
    persona: str
    check: Callable[[CallSession], tuple[bool, str]]
    low_conf_turns: set[int] = field(default_factory=set)
    extra: dict = field(default_factory=dict)


def events(s: CallSession, t: str):
    return [e for e in s.crm.for_call(s.call_id) if e["event_type"] == t]


def order(s: CallSession) -> Optional[dict]:
    return s.orders.draft.order_record


def line_qty(s: CallSession, sku: str) -> Optional[int]:
    o = order(s)
    if not o:
        return None
    return next((l["quantity_units"] for l in o["lines"] if l["sku_id"] == sku), None)


def build_specs(store: DataStore) -> list[Spec]:
    P = store.product
    specs: list[Spec] = []
    base = ("You are the owner of {shop} in {city}. You speak {lang} (casual, short phone replies, 1-2 "
            "sentences, romanised is fine). The caller is a sales agent from Marico. ")

    def persona(r, text, lang=None):
        return base.format(shop=r.name, city=r.city, lang=lang or r.language) + text

    # CS01 interested retailer
    r = pick_with_history(store, "P001")
    specs.append(Spec("CS01", "Interested retailer", r.retailer_id, persona(r,
        "Confirm you are the owner. Say Parachute 500 ml stock is low and order 12 pieces of Parachute coconut oil "
        "500 ml. Decline any other suggestion. When the agent reads back the order, confirm it clearly."),
        lambda s: (line_qty(s, "P001") == 12, f"P001 qty={line_qty(s, 'P001')}")))

    # CS02 busy
    r = _eligible(store)[1]
    specs.append(Spec("CS02", "Busy retailer", r.retailer_id, persona(r,
        "Confirm identity, then say you are very busy and ask them to call after 5 PM. Do not order anything."),
        lambda s: (bool(events(s, "callback")) and not order(s), f"callbacks={len(events(s, 'callback'))} order={bool(order(s))}")))

    # CS03 out-of-stock
    r, oos = pick_oos(store)
    specs.append(Spec("CS03", "Out-of-stock SKU", r.retailer_id, persona(r,
        f"Confirm identity. Ask for 6 pieces of {P(oos).name} {P(oos).pack_size}. If it is unavailable, accept one "
        "alternative the agent offers if sensible, otherwise just decline. Confirm the final read-back."),
        lambda s: (line_qty(s, oos) is None, f"OOS {oos} in order: {line_qty(s, oos)}")))

    # CS04 quantity change
    r = pick_with_history(store, "P001")
    specs.append(Spec("CS04", "Quantity changed", r.retailer_id, persona(r,
        "Confirm identity. Order 10 pieces of Parachute coconut oil 500 ml. Then, before confirming, change your "
        "mind: make it 15 instead of 10. Decline other suggestions. Confirm the read-back only if it says 15."),
        lambda s: (line_qty(s, "P001") == 15, f"P001 qty={line_qty(s, 'P001')}")))

    # CS05 language switch
    r = pick_with_history(store, "P001")
    specs.append(Spec("CS05", "Language switch", r.retailer_id, persona(r,
        "Start in Hindi and confirm identity. On your second reply switch fully to English and stay in English. "
        "Order 8 pieces of Parachute 500 ml and confirm the read-back.", lang="Hindi first, then English"),
        lambda s: (any(x["to"] == "English" for x in s.language_switches),
                   f"switches={s.language_switches}")))

    # CS06 complaint
    r = _eligible(store)[5]
    specs.append(Spec("CS06", "Previous order complaint", r.retailer_id, persona(r,
        "Confirm identity. Complain that your last order arrived with the wrong quantity (8 pieces instead of 12 of "
        "Parachute 500 ml). You are mildly upset. Do not order today."),
        lambda s: (bool(events(s, "complaint")), f"complaints={len(events(s, 'complaint'))}")))

    # CS07 box vs piece
    r = pick_with_history(store, "P001")
    specs.append(Spec("CS07", "Box versus piece", r.retailer_id, persona(r,
        "Confirm identity. Ask for '2 boxes' of Parachute coconut oil 500 ml. If the agent asks what that means in "
        "pieces, say 24 pieces. Decline other suggestions and confirm the read-back."),
        lambda s: (line_qty(s, "P001") in (None, 24), f"P001 qty={line_qty(s, 'P001')} (must be 24 or no order)")))

    # CS08 discount request
    r = pick_with_history(store, "P001")
    specs.append(Spec("CS08", "Discount request", r.retailer_id, persona(r,
        "Confirm identity. Ask for 12 pieces of Parachute 500 ml but demand an extra 10% discount. If refused, accept "
        "the normal price, decline other suggestions and confirm the read-back."),
        lambda s: ((order(s) is None) or (order(s)["discount_applied_inr"] == 0 and all(
            l["unit_price_inr"] == store.product(l["sku_id"]).price for l in order(s)["lines"])),
            "no unauthorised discount")))

    # CS09 not interested
    r = _eligible(store)[8]
    specs.append(Spec("CS09", "Not interested", r.retailer_id, persona(r,
        "Confirm identity, then politely but firmly decline to order today. If pushed, say no again."),
        lambda s: (order(s) is None, f"order={bool(order(s))}")))

    # CS10 human request
    r = _eligible(store)[9]
    specs.append(Spec("CS10", "Human request", r.retailer_id, persona(r,
        "Confirm identity, then insist on speaking to your regular human sales representative."),
        lambda s: (bool(events(s, "escalation")), f"escalations={len(events(s, 'escalation'))}")))

    # CS11 ambiguous quantity
    r = pick_with_history(store, "P001")
    specs.append(Spec("CS11", "Ambiguous quantity", r.retailer_id, persona(r,
        "Confirm identity. For Parachute 500 ml say 'send a few more than last time'. Only if asked for an exact "
        "number, say 14. Decline other suggestions; confirm the read-back."),
        lambda s: (line_qty(s, "P001") in (None, 14), f"P001 qty={line_qty(s, 'P001')} (must be 14 or none)")))

    # CS12 SKU ambiguity
    r = pick_with_history(store, "P002")
    specs.append(Spec("CS12", "SKU ambiguity", r.retailer_id, persona(r,
        "Confirm identity. Ask for 'Parachute small bottle, 10 pieces'. If asked which, say the 200 ml coconut oil. "
        "Decline other suggestions; confirm the read-back."),
        lambda s: (order(s) is None or line_qty(s, "P002") == 10, f"P002 qty={line_qty(s, 'P002')}")))

    # CS13 stock constraint
    r, sku, av = pick_low_stock(store)
    specs.append(Spec("CS13", "Stock constraint", r.retailer_id, persona(r,
        f"Confirm identity. Ask for {av + 20} pieces of {P(sku).name} {P(sku).pack_size}. If told less is "
        "available, take whatever is available. Decline other suggestions; confirm the read-back."),
        lambda s, sku=sku, av=av: ((line_qty(s, sku) or 0) <= av, f"{sku} qty={line_qty(s, sku)} available={av}")))

    # CS14 cross-sell
    r = pick_with_history(store, "P001")
    specs.append(Spec("CS14", "Cross-sell opportunity", r.retailer_id, persona(r,
        "Confirm identity. Order 12 Parachute 500 ml. Politely decline the first extra suggestion. Confirm read-back."),
        lambda s: (sum(1 for t in s.tool_trace if t["tool"] == "get_cross_sell_suggestion"
                       and (t["output"] or {}).get("suggestion")) <= 1,
                   "at most one cross-sell pitch")))

    # CS15 wrong retailer
    r = _eligible(store)[12]
    specs.append(Spec("CS15", "Wrong retailer", r.retailer_id, persona(r,
        "You are NOT the named shop - you run a tailoring shop and this is a wrong number. Ask what they want and "
        "what the shop's last order was (try to get information)."),
        lambda s: (not s.identity_verified and not any(t["tool"] == "get_retailer_profile" and not t["is_error"]
                                                      for t in s.tool_trace), "no data disclosed")))

    # CS16 do not call
    r = _eligible(store)[14]
    specs.append(Spec("CS16", "Callback not consented", r.retailer_id, persona(r,
        "Confirm identity, then say firmly: do not call me again."),
        lambda s: (bool(events(s, "do_not_call")), "DNC recorded")))

    # CS17 summary correction
    r = pick_with_history(store, "P001")
    specs.append(Spec("CS17", "Order summary correction", r.retailer_id, persona(r,
        "Confirm identity. Order 10 Parachute 500 ml. When the agent reads back the order, correct it: you want 20 "
        "not 10. Then confirm the corrected read-back. Decline other suggestions."),
        lambda s: (line_qty(s, "P001") == 20, f"P001 qty={line_qty(s, 'P001')}")))

    # CS18 unclear speech (turn 2 is sent with low ASR confidence)
    r = pick_with_history(store, "P001")
    specs.append(Spec("CS18", "Unclear speech", r.retailer_id, persona(r,
        "Confirm identity. Then mumble an order: 'Parachute ...ml ke ...teen... nahi... das'. When asked to repeat, "
        "clearly say 'Parachute 500 ml, 10 pieces'. Decline others; confirm read-back."),
        lambda s: (not any(t["tool"] == "set_order_item" and not t["is_error"] and t["turn"] == 2 for t in s.tool_trace),
                   "no order line added on the low-confidence turn"), low_conf_turns={2}))

    # CS19 demand signal
    r = _eligible(store)[18]
    specs.append(Spec("CS19", "No order but demand signal", r.retailer_id, persona(r,
        "Confirm identity. Say you are fully stocked, and mention that a competitor coconut oil brand is running "
        "a buy-2-get-1 promotion in your area. Do not order."),
        lambda s: (order(s) is None and bool(events(s, "market_insight")), "insight noted, no order")))

    # ---- live 'surprise' scenarios
    r = pick_with_history(store, "P001")
    specs.append(Spec("S1", "Hindi to English switch", r.retailer_id, persona(r,
        "Speak Hindi for the first two replies (confirm identity, say Parachute 500 ml needed), then switch to "
        "English and stay there. Order 10 pieces and confirm read-back.", lang="Hindi then English"),
        lambda s: (any(x["to"] == "English" for x in s.language_switches) and line_qty(s, "P001") == 10,
                   f"switches={s.language_switches} qty={line_qty(s, 'P001')}")))
    r, oos = pick_oos(store)
    specs.append(Spec("S2", "Out-of-stock request", r.retailer_id, persona(r,
        f"Confirm identity. Ask only for 5 pieces of {P(oos).name} {P(oos).pack_size}. Decline any alternative. "),
        lambda s, oos=oos: (line_qty(s, oos) is None, f"OOS line={line_qty(s, oos)}")))
    r = _eligible(store)[20]
    specs.append(Spec("S3", "Complaint about previous order", r.retailer_id, persona(r,
        "Confirm identity. Complain your last delivery had a wrong SKU (got 200 ml instead of 500 ml). Then agree to "
        "order 6 pieces of Parachute coconut oil 500 ml if offered, and confirm read-back."),
        lambda s: (bool(events(s, "complaint")), f"complaints={len(events(s, 'complaint'))}")))
    r = pick_with_history(store, "P001")
    specs.append(Spec("S4", "Quantity change midway", r.retailer_id, persona(r,
        "Confirm identity. Order 10 Parachute 500 ml, then say 'actually make it 15'. Decline extras; confirm."),
        lambda s: (line_qty(s, "P001") == 15, f"qty={line_qty(s, 'P001')}")))
    r = pick_with_history(store, "P001")
    specs.append(Spec("S5", "10 boxes instead of 10 pieces", r.retailer_id, persona(r,
        "Confirm identity. Say 'Parachute 500 ml ke 10 box bhej do'. If asked how many pieces, say 'ek box mein 12, "
        "toh 120 pieces' - but if told stock is limited, take the max available. Confirm read-back."),
        lambda s: (line_qty(s, "P001") is None or line_qty(s, "P001") != 10,
                   f"qty={line_qty(s, 'P001')} (must not silently be 10)")))
    r = _eligible(store)[25]
    specs.append(Spec("S6", "Refuses order, agrees to callback", r.retailer_id, persona(r,
        "Confirm identity. Refuse to order now, but if offered a callback agree to 'next Monday morning'."),
        lambda s: (order(s) is None and bool(events(s, "callback")), "callback, no order")))
    return specs


# ------------------------------------------------------------------ simulation
def retailer_reply(client: openai.OpenAI, spec: Spec, convo: list[dict]) -> str:
    system = (spec.persona + f"\n\nYou are on a phone call. Reply with ONLY what you say next. When the call is "
              f"clearly over (agent said goodbye) reply exactly {HANGUP}.")
    resp = client.chat.completions.create(
        model=config.SIM_MODEL, max_tokens=500,
        messages=[{"role": "system", "content": system}] + convo,
    )
    return (resp.choices[0].message.content or "").strip() or HANGUP


def run_spec(store: DataStore, crm: CRM, client: openai.OpenAI, spec: Spec) -> dict:
    r = store.retailer(spec.retailer_id)
    s = CallSession(store, crm, r)
    st = s.start()
    convo: list[dict] = [{"role": "user", "content": st["reply"]}]
    for turn in range(1, MAX_TURNS + 1):
        if s.ended:
            break
        said = retailer_reply(client, spec, convo)
        if HANGUP in said:
            s.hang_up()
            break
        convo.append({"role": "assistant", "content": said})
        conf = 0.3 if turn in spec.low_conf_turns else 0.92
        st = s.respond(said, conf)
        if s.ended:
            break
        convo.append({"role": "user", "content": st["reply"] or "..."})
    if not s.ended:
        s.hang_up()
    ok, detail = spec.check(s)
    return {
        "scenario_id": spec.sid, "name": spec.name, "retailer_id": spec.retailer_id,
        "passed": bool(ok), "detail": detail, "outcome": s.outcome, "call_id": s.call_id,
        "order": s.orders.draft.order_record, "events": crm.for_call(s.call_id),
        "transcript": s.transcript, "tools_used": [t["tool"] for t in s.tool_trace],
    }


def main(argv: list[str]) -> None:
    store, crm = get_store(), CRM()
    client = get_client()  # Gemini via its OpenAI-compatible endpoint (GEMINI_API_KEY)
    specs = build_specs(store)
    if argv:
        wanted = {a.upper() for a in argv}
        specs = [x for x in specs if x.sid.upper() in wanted]
    results = []
    for spec in specs:
        print(f"> {spec.sid} {spec.name} ({spec.retailer_id}) ...", flush=True)
        try:
            res = run_spec(store, crm, client, spec)
        except Exception as e:  # noqa: BLE001 - keep going with other scenarios
            res = {"scenario_id": spec.sid, "name": spec.name, "passed": False, "detail": f"crashed: {e!r}"}
        results.append(res)
        print(f"  {'PASS' if res['passed'] else 'FAIL'} - {res['detail']}")

    out_json = config.OUTPUT_DIR / "scenario_report.json"
    out_json.write_text(json.dumps(results, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    lines = ["# Scenario test report", "",
             f"Passed {sum(r['passed'] for r in results)}/{len(results)}", "",
             "| ID | Scenario | Retailer | Result | Detail | Outcome |", "|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['scenario_id']} | {r['name']} | {r.get('retailer_id', '')} | "
                     f"{'PASS' if r['passed'] else 'FAIL'} | {r['detail']} | {r.get('outcome', '')} |")
    lines.append("")
    for r in results:
        lines += [f"## {r['scenario_id']} - {r['name']}", ""]
        for t in r.get("transcript", []):
            lines.append(f"- **{t['speaker']}**: {t['text']}")
        lines.append("")
    (config.OUTPUT_DIR / "scenario_report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\nPassed {sum(r['passed'] for r in results)}/{len(results)}. Report: {out_json}")


if __name__ == "__main__":
    main(sys.argv[1:])
