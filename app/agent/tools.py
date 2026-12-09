"""Tool schemas exposed to the LLM and their deterministic implementations.

The LLM owns the conversation (language, tone, what to say next). Every business
decision that must be correct - SKU identity, stock, quantity units, price,
order state, confirmation - is made here in code. The LLM cannot add an
out-of-stock SKU, exceed stock, skip the read-back, or invent a price.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Callable

from .. import config
from ..quantity import interpret_quantity, normalise_unit_quantity

if TYPE_CHECKING:
    from .session import CallSession


def _obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


TOOLS: list[dict] = [
    {
        "name": "verify_identity",
        "description": (
            "Record whether the person on the phone is the intended retailer (owner or someone authorised to "
            "order for the shop). Call this as soon as they answer the identity question. Until it is called "
            "with is_correct_retailer=true, purchase history and recommendations are locked. If it is the "
            "wrong person/shop, do NOT reveal any purchase information; apologise and end the call."
        ),
        "input_schema": _obj({
            "is_correct_retailer": {"type": "boolean"},
            "speaker_role": {"type": "string", "description": "owner | staff_authorised | wrong_party | unknown"},
        }, ["is_correct_retailer", "speaker_role"]),
    },
    {
        "name": "get_retailer_profile",
        "description": (
            "Return the verified retailer's purchase history (per SKU: last qty, previous qty, average monthly "
            "qty, days since last order), preferences, distributor and any recent complaints/callbacks. "
            "Use it to personalise the conversation (e.g. 'last time you took 12 pieces of 500 ml')."
        ),
        "input_schema": _obj({}, []),
    },
    {
        "name": "get_replenishment_suggestions",
        "description": (
            "Return SKUs that are due for replenishment, each with a suggested quantity, the reason, and live "
            "distributor stock. Suggested quantities are already capped at available stock. Use these to "
            "propose quantities; the retailer always has the final say."
        ),
        "input_schema": _obj({}, []),
    },
    {
        "name": "get_cross_sell_suggestion",
        "description": (
            "Return at most one relevant cross-sell / upsell idea for this retailer (tagged opportunity, peer "
            "whitespace, trade-up), in stock and not already in the cart. Call only after the core "
            "replenishment items are captured and the retailer is receptive. Pitch it once, in one sentence, "
            "and accept a 'no' gracefully."
        ),
        "input_schema": _obj({}, []),
    },
    {
        "name": "search_products",
        "description": (
            "Resolve a spoken product phrase (any language, e.g. 'Parachute chhoti bottle', 'Saffola Gold', "
            "'nariyal tel 500 ml') to catalogue SKUs with price and pack size. Returns status resolved | "
            "ambiguous | no_match. If ambiguous, ask the retailer to choose the pack size - never guess."
        ),
        "input_schema": _obj({"query": {"type": "string"}}, ["query"]),
    },
    {
        "name": "check_stock",
        "description": (
            "Check the mapped distributor's available stock for a SKU. If it is out of stock or short, returns "
            "in-stock alternatives. Always check before suggesting a product."
        ),
        "input_schema": _obj({"sku_id": {"type": "string"}}, ["sku_id"]),
    },
    {
        "name": "interpret_quantity",
        "description": (
            "Convert a colloquial quantity phrase into sellable units for a SKU, e.g. 'ek darjan', 'aadha "
            "darjan', '10 litre', 'same as last time', '2 box'. Returns needs_clarification for boxes/cartons "
            "(no conversion is defined) and vague amounts ('thoda zyada', 'a few more') - then ask the retailer."
        ),
        "input_schema": _obj({
            "phrase": {"type": "string"},
            "sku_id": {"type": "string", "description": "SKU the quantity refers to, if known; else empty string"},
        }, ["phrase", "sku_id"]),
    },
    {
        "name": "set_order_item",
        "description": (
            "Add a SKU to the order or REPLACE its quantity (latest instruction wins; use it when the retailer "
            "changes a quantity). quantity + unit is normalised in code: unit may be piece/pack/bottle/dozen/"
            "litre/kg. Box/carton is rejected because no conversion exists. Rejects out-of-stock and "
            "over-stock quantities and returns the available quantity."
        ),
        "input_schema": _obj({
            "sku_id": {"type": "string"},
            "quantity": {"type": "number"},
            "unit": {"type": "string", "description": "piece (default), dozen, litre, kg, ..."},
            "source": {"type": "string",
                       "enum": ["retailer_request", "replenishment_suggestion", "cross_sell", "upsell"]},
        }, ["sku_id", "quantity", "unit", "source"]),
    },
    {
        "name": "remove_order_item",
        "description": "Remove a SKU from the order.",
        "input_schema": _obj({"sku_id": {"type": "string"}}, ["sku_id"]),
    },
    {
        "name": "read_back_order",
        "description": (
            "Freeze the current cart for confirmation and return every line with total value. You MUST then "
            "read all lines (product, pack size, quantity) and the total to the retailer and ask for explicit "
            "confirmation. Any later change requires calling this again."
        ),
        "input_schema": _obj({}, []),
    },
    {
        "name": "confirm_order",
        "description": (
            "Finalise the order. Only call after read_back_order AND an explicit yes from the retailer to that "
            "exact summary. Pass the retailer's exact confirming words. Creates the structured order record "
            "for the distributor's order management system."
        ),
        "input_schema": _obj({"retailer_confirmation_utterance": {"type": "string"}},
                             ["retailer_confirmation_utterance"]),
    },
    {
        "name": "switch_language",
        "description": (
            "Switch the spoken language of the call (affects speech recognition and voice). Call when the "
            "retailer switches language or asks you to, then continue in that language without losing context."
        ),
        "input_schema": _obj({"language": {"type": "string",
                                           "enum": sorted(config.LANGUAGE_LOCALES.keys())}}, ["language"]),
    },
    {
        "name": "schedule_callback",
        "description": "Create a callback task when the retailer is busy or asks to be called later.",
        "input_schema": _obj({
            "preferred_time": {"type": "string", "description": "As stated, e.g. 'today after 5 PM'"},
            "reason": {"type": "string"},
        }, ["preferred_time", "reason"]),
    },
    {
        "name": "log_complaint",
        "description": (
            "Record a complaint (wrong quantity/SKU delivered, damaged goods, delivery delay, pricing, "
            "scheme not received, etc.). Always acknowledge and log; never dismiss."
        ),
        "input_schema": _obj({
            "category": {"type": "string",
                         "enum": ["wrong_quantity", "wrong_sku", "damaged", "delivery_delay", "pricing",
                                  "scheme_or_discount", "service", "other"]},
            "details": {"type": "string"},
            "needs_human_followup": {"type": "boolean"},
        }, ["category", "details", "needs_human_followup"]),
    },
    {
        "name": "escalate_to_human",
        "description": (
            "Hand over to a human sales representative: when the retailer asks for a person, for discount or "
            "credit negotiations you are not authorised for, angry/complex complaints, or anything you cannot "
            "handle. Do not obstruct a request for a human."
        ),
        "input_schema": _obj({
            "reason": {"type": "string"},
            "urgency": {"type": "string", "enum": ["low", "medium", "high"]},
        }, ["reason", "urgency"]),
    },
    {
        "name": "set_do_not_call",
        "description": "Record the retailer's request not to be called again. Respect it immediately.",
        "input_schema": _obj({"reason": {"type": "string"}}, ["reason"]),
    },
    {
        "name": "log_market_insight",
        "description": (
            "Capture market intelligence mentioned by the retailer: competitor promotions/prices, demand "
            "trends, new launches, stock-outs, scheme feedback."
        ),
        "input_schema": _obj({
            "insight_type": {"type": "string",
                             "enum": ["competitor_promotion", "competitor_price", "demand_signal",
                                      "product_feedback", "other"]},
            "details": {"type": "string"},
        }, ["insight_type", "details"]),
    },
    {
        "name": "end_call",
        "description": "Mark the call as finished with an outcome. Say your closing line in the same turn.",
        "input_schema": _obj({
            "outcome": {"type": "string",
                        "enum": ["order_placed", "declined", "callback_scheduled", "escalated_to_human",
                                 "wrong_party", "do_not_call", "stocked_up", "complaint_logged", "other"]},
            "summary": {"type": "string"},
        }, ["outcome", "summary"]),
    },
]

# Same tools in OpenAI Chat Completions "function calling" format
OPENAI_TOOLS: list[dict] = [
    {
        "type": "function",
        "function": {"name": t["name"], "description": t.get("description", ""), "parameters": t["input_schema"]},
    }
    for t in TOOLS
]

LOCKED_UNTIL_VERIFIED = {"get_retailer_profile", "get_replenishment_suggestions", "get_cross_sell_suggestion"}


class ToolExecutor:
    def __init__(self, session: "CallSession"):
        self.s = session
        self._handlers: dict[str, Callable[[dict], Any]] = {
            t["name"]: getattr(self, f"_t_{t['name']}") for t in TOOLS
        }

    def run(self, name: str, args: dict) -> tuple[str, bool]:
        """Execute a tool. Returns (json_result, is_error)."""
        handler = self._handlers.get(name)
        if handler is None:
            return json.dumps({"error": f"unknown tool {name}"}), True
        if name in LOCKED_UNTIL_VERIFIED and not self.s.identity_verified:
            return json.dumps({"error": "identity_not_verified",
                               "message": "Confirm you are speaking to the right retailer first "
                                          "(verify_identity). Do not reveal any purchase details."}), True
        if self.s.ended and name != "end_call":
            return json.dumps({"error": "call_already_ended"}), True
        try:
            result = handler(args or {})
            is_err = isinstance(result, dict) and result.get("ok") is False
            return json.dumps(result, ensure_ascii=False, default=str), is_err
        except Exception as e:  # noqa: BLE001 - surface the error to the model, never crash the call
            return json.dumps({"error": type(e).__name__, "message": str(e)}), True

    # ------------------------------------------------------------ handlers
    def _t_verify_identity(self, a: dict) -> dict:
        self.s.identity_verified = bool(a.get("is_correct_retailer"))
        self.s.speaker_role = a.get("speaker_role", "unknown")
        if not self.s.identity_verified:
            return {"ok": True, "verified": False,
                    "instruction": "Wrong party: do not share any order history or business details. "
                                   "Apologise politely and end the call (outcome wrong_party)."}
        return {"ok": True, "verified": True}

    def _t_get_retailer_profile(self, a: dict) -> dict:
        r = self.s.retailer
        st = self.s.store
        history = []
        for h in st.purchase_history(r.retailer_id):
            p = st.product(h.sku_id)
            history.append({
                "sku_id": h.sku_id, "product": p.name, "pack_size": p.pack_size,
                "last_order_qty": h.last_qty, "previous_order_qty": h.prev_qty,
                "avg_monthly_qty": h.avg_monthly_qty, "days_since_last_order": h.days_since_last,
                "last_order_date": h.order_date,
            })
        history.sort(key=lambda x: x["days_since_last_order"])
        return {
            "retailer_id": r.retailer_id, "name": r.name, "city": r.city, "outlet_type": r.outlet_type,
            "segment": r.segment, "distributor_id": r.distributor_id,
            "preferred_brands": r.preferred_brands, "purchase_frequency_days": r.purchase_frequency_days,
            "typical_order_value_inr": r.typical_order_value,
            "purchase_history": history,
            "recent_crm_events": [
                {k: e.get(k) for k in ("event_type", "created_at", "category", "details", "preferred_time", "status")}
                for e in self.s.crm.recent_for_retailer(r.retailer_id)
            ],
        }

    def _t_get_replenishment_suggestions(self, a: dict) -> dict:
        recs = self.s.recommender.replenishment(self.s.retailer.retailer_id)
        return {"ok": True, "suggestions": recs,
                "guidance": "Lead with the 2-3 most due items. Quote last order quantity, suggest a quantity, "
                            "let the retailer decide. Never suggest out-of-stock items."}

    def _t_get_cross_sell_suggestion(self, a: dict) -> dict:
        s = self.s
        if s.cross_sell_pitched >= 1:
            return {"ok": True, "suggestion": None,
                    "instruction": "A cross-sell was already offered this call. Do not push another."}
        if s.has_event("complaint") or s.has_event("callback") or s.has_event("escalation"):
            return {"ok": True, "suggestion": None,
                    "instruction": "Not appropriate after a complaint / callback / escalation in this call."}
        recs = s.recommender.cross_sell(s.retailer.retailer_id, exclude_skus=set(s.orders.draft.lines))
        if not recs:
            return {"ok": True, "suggestion": None, "instruction": "No relevant cross-sell; skip it."}
        s.cross_sell_pitched += 1
        return {"ok": True, "suggestion": recs[0],
                "instruction": "Offer this once, briefly, with the reason. If declined, move on."}

    def _t_search_products(self, a: dict) -> dict:
        hist = {h.sku_id for h in self.s.store.purchase_history(self.s.retailer.retailer_id)} \
            if self.s.identity_verified else None
        res = self.s.catalog.search(a.get("query", ""), history_skus=hist)
        for c in res.get("candidates", []):
            st = self.s.store.stock(self.s.retailer.distributor_id, c["sku_id"])
            c["distributor_stock"] = st.available
            c["stock_status"] = st.status
        return res

    def _t_check_stock(self, a: dict) -> dict:
        sku = a.get("sku_id", "").upper()
        p = self.s.store.product(sku)
        st = self.s.store.stock(self.s.retailer.distributor_id, sku)
        in_cart = self.s.orders.draft.lines.get(sku)
        res = {
            "sku_id": sku, "product": p.name, "pack_size": p.pack_size,
            "distributor_id": st.distributor_id, "available_units": st.available,
            "stock_status": st.status, "stock_as_of": st.last_updated,
            "price_inr": p.price, "mrp_inr": p.mrp, "in_cart_qty": in_cart.quantity_units if in_cart else 0,
        }
        if st.available <= 0 or st.status.lower() == "low stock":
            res["alternatives_in_stock"] = self.s.recommender.alternatives(self.s.retailer.retailer_id, sku)
        return res

    def _t_interpret_quantity(self, a: dict) -> dict:
        sku = (a.get("sku_id") or "").upper()
        product = self.s.store.products.get(sku) if sku else None
        last = None
        if product:
            last = next((h.last_qty for h in self.s.store.purchase_history(self.s.retailer.retailer_id)
                         if h.sku_id == sku), None)
        return interpret_quantity(a.get("phrase", ""), product, last).to_dict()

    def _t_set_order_item(self, a: dict) -> dict:
        sku = a.get("sku_id", "").upper()
        product = self.s.store.product(sku)
        q = normalise_unit_quantity(float(a.get("quantity", 0)), a.get("unit", "piece"), product)
        if q.status != "ok":
            return {"ok": False, "error": "quantity_needs_clarification", **q.to_dict()}
        res = self.s.orders.set_line(sku, q.units, a.get("source", "retailer_request"))
        if not res.get("ok") and res.get("error") in {"out_of_stock", "exceeds_stock"}:
            res["alternatives_in_stock"] = self.s.recommender.alternatives(self.s.retailer.retailer_id, sku)
        res["quantity_interpretation"] = q.interpretation
        return res

    def _t_remove_order_item(self, a: dict) -> dict:
        return self.s.orders.remove_line(a.get("sku_id", ""))

    def _t_read_back_order(self, a: dict) -> dict:
        return self.s.orders.read_back()

    def _t_confirm_order(self, a: dict) -> dict:
        res = self.s.orders.confirm(a.get("retailer_confirmation_utterance", ""), self.s.language)
        if res.get("ok"):
            self.s.outcome = "order_placed"
        return res

    def _t_switch_language(self, a: dict) -> dict:
        lang = a.get("language", "")
        if lang not in config.LANGUAGE_LOCALES:
            return {"ok": False, "error": "unsupported_language", "supported": sorted(config.LANGUAGE_LOCALES)}
        prev = self.s.language
        self.s.language = lang
        self.s.language_switches.append({"from": prev, "to": lang, "turn": self.s.turn_count})
        return {"ok": True, "language": lang, "locale": config.LANGUAGE_LOCALES[lang],
                "instruction": f"Reply in {lang} from now on; keep all order context."}

    def _t_schedule_callback(self, a: dict) -> dict:
        ev = self.s.log_event("callback", preferred_time=a.get("preferred_time"), reason=a.get("reason"))
        return {"ok": True, "task_id": ev["event_id"]}

    def _t_log_complaint(self, a: dict) -> dict:
        ev = self.s.log_event("complaint", category=a.get("category"), details=a.get("details"),
                              needs_human_followup=bool(a.get("needs_human_followup")))
        if a.get("needs_human_followup"):
            self.s.log_event("escalation", reason=f"Complaint follow-up: {a.get('details')}", urgency="medium")
        return {"ok": True, "ticket_id": ev["event_id"],
                "instruction": "Tell the retailer the ticket is logged and a representative will follow up. "
                               "Do not promise a refund, credit or discount."}

    def _t_escalate_to_human(self, a: dict) -> dict:
        ev = self.s.log_event("escalation", reason=a.get("reason"), urgency=a.get("urgency", "medium"))
        return {"ok": True, "escalation_id": ev["event_id"],
                "instruction": "Tell the retailer a sales representative will call back; offer a time if useful."}

    def _t_set_do_not_call(self, a: dict) -> dict:
        self.s.log_event("do_not_call", reason=a.get("reason"))
        return {"ok": True, "instruction": "Apologise for the disturbance, confirm they won't be called, end call."}

    def _t_log_market_insight(self, a: dict) -> dict:
        ev = self.s.log_event("market_insight", insight_type=a.get("insight_type"), details=a.get("details"))
        return {"ok": True, "insight_id": ev["event_id"]}

    def _t_end_call(self, a: dict) -> dict:
        outcome = a.get("outcome", "other")
        if outcome == "order_placed" and self.s.orders.draft.status != "CONFIRMED":
            return {"ok": False, "error": "no_confirmed_order",
                    "message": "No order has been confirmed; choose another outcome or finish the order."}
        if self.s.orders.draft.status not in {"CONFIRMED", "CANCELLED"} and self.s.orders.draft.lines:
            self.s.orders.cancel(f"call ended without confirmation ({outcome})")
        self.s.outcome = "order_placed" if self.s.orders.draft.status == "CONFIRMED" else outcome
        self.s.summary = a.get("summary", "")
        self.s.ended = True
        return {"ok": True, "outcome": self.s.outcome}
