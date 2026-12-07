"""Call planner: decides WHO to call, WHEN, and in what order.

Priority score (0-100) for each retailer:
  * Replenishment urgency (40%): share of the retailer's value that is "due"
    (Days_Since_Last_Order >= 0.8 x Purchase_Frequency_Days), capped.
  * Value at stake (30%): Typical_Order_Value relative to the max in the base.
  * Opportunity (15%): has a tagged cross-sell / upsell opportunity with stock.
  * Serviceability (15%): share of due SKUs the mapped distributor can fulfil now.

Hard rules (never overridden by score):
  * Do-Not-Call retailers are excluded.
  * Calls are slotted only inside the retailer's preferred calling window.
  * Pending callbacks the retailer asked for are scheduled first, at the agreed time.
  * Retailers with an open complaint get a human call, not an AI sales call.
"""
from __future__ import annotations

from datetime import datetime, time

from .crm import CRM
from .data_store import DataStore


def _parse_window(window: str) -> tuple[time, time]:
    try:
        a, b = window.split("-")
        h1, m1 = map(int, a.strip().split(":"))
        h2, m2 = map(int, b.strip().split(":"))
        return time(h1, m1), time(h2, m2)
    except Exception:  # noqa: BLE001 - malformed window -> business hours
        return time(10, 0), time(19, 0)


class CallPlanner:
    def __init__(self, store: DataStore, crm: CRM):
        self.store = store
        self.crm = crm

    def score(self, retailer_id: str) -> dict:
        r = self.store.retailer(retailer_id)
        hist = self.store.purchase_history(r.retailer_id)
        total_val = sum(h.avg_monthly_qty * self.store.product(h.sku_id).price for h in hist) or 1.0
        due = [h for h in hist if h.days_since_last >= 0.8 * r.purchase_frequency_days]
        due_val = sum(h.avg_monthly_qty * self.store.product(h.sku_id).price for h in due)
        fulfillable = [h for h in due if self.store.stock(r.distributor_id, h.sku_id).available > 0]

        urgency = min(1.0, due_val / total_val * 1.5)
        max_tov = max((x.typical_order_value for x in self.store.retailers.values()), default=1.0) or 1.0
        value = r.typical_order_value / max_tov
        opportunity = 0.0 if r.cross_sell_opportunity.lower().startswith("no clear") else 1.0
        service = (len(fulfillable) / len(due)) if due else 0.5
        score = 100 * (0.40 * urgency + 0.30 * value + 0.15 * opportunity + 0.15 * service)
        return {
            "retailer_id": r.retailer_id,
            "retailer_name": r.name,
            "city": r.city,
            "language": r.language,
            "segment": r.segment,
            "distributor_id": r.distributor_id,
            "calling_window": r.calling_window,
            "priority_score": round(score, 1),
            "due_skus": len(due),
            "due_value_inr": round(due_val, 0),
            "typical_order_value_inr": r.typical_order_value,
            "cross_sell_opportunity": r.cross_sell_opportunity,
            "do_not_call": r.do_not_call,
        }

    def plan(self, now: datetime | None = None, limit: int = 100) -> dict:
        now = now or datetime.now()
        callbacks = {c["retailer_id"]: c for c in self.crm.pending_callbacks()}
        dnc_runtime = self.crm.dnc_set()
        open_complaints = self.crm.open_complaint_retailers()

        plan, excluded = [], []
        for rid, r in self.store.retailers.items():
            if r.do_not_call or rid in dnc_runtime:
                excluded.append({"retailer_id": rid, "retailer_name": r.name, "reason": "Do-Not-Call"})
                continue
            if rid in open_complaints:
                excluded.append({"retailer_id": rid, "retailer_name": r.name,
                                 "reason": "Open complaint - routed to human sales rep"})
                continue
            row = self.score(rid)
            start, end = _parse_window(r.calling_window)
            row["in_window_now"] = start <= now.time() <= end
            row["slot"] = f"{start.strftime('%H:%M')}-{end.strftime('%H:%M')}"
            if rid in callbacks:
                row["priority_score"] = 100.0
                row["callback_requested"] = callbacks[rid].get("preferred_time")
                row["reason"] = "Retailer requested a callback"
            elif row["due_skus"] == 0:
                row["reason"] = "Nothing due yet - low priority"
            else:
                row["reason"] = f"{row['due_skus']} SKUs due for replenishment (~INR {row['due_value_inr']:,.0f}/month)"
            plan.append(row)

        plan.sort(key=lambda x: (-x["priority_score"], x["retailer_id"]))
        return {"generated_at": now.isoformat(timespec="seconds"), "calls": plan[:limit], "excluded": excluded}
