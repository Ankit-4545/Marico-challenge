"""Recommendation engine: WHAT to recommend, HOW MUCH, and WHEN to cross-sell.

All logic is deterministic and explainable (every recommendation carries a
`reason`), which matters for sales-team trust and for audit.

1. Replenishment (what & how much)
   For every SKU the retailer has bought:
     daily_rate      = Average_Monthly_Quantity / 30
     cycle_days      = retailer Purchase_Frequency_Days
     est_on_hand     = max(0, Last_Order_Qty - daily_rate * Days_Since_Last_Order)
     cycle_need      = daily_rate * (cycle_days + SAFETY_DAYS)
     suggested_qty   = ceil(cycle_need - est_on_hand), blended 70/30 with last order qty
                       so we stay close to the retailer's habit, floored at MOQ,
                       capped at distributor stock and at 2x the largest recent order.
     due_ratio       = Days_Since_Last_Order / cycle_days (>= 0.8 means "due")
   Ranked by due_ratio x line value.

2. Cross-sell / upsell (what else)
   a. The Cross_Sell_Opportunity tagged for the retailer in Retailer_Preferences
      (e.g. "Parachute 200 ml to 500 ml trade-up", "Saffola Oats cross-sell").
   b. Peer-based: SKUs that >= 40% of retailers in the same segment and outlet
      type buy, but this retailer does not ("stores like yours also stock...").
   c. Preferred-brand affinity bonus.
   Only in-stock SKUs not already in the cart are offered; maximum one pitch per call.
"""
from __future__ import annotations

import math
from collections import Counter
from functools import lru_cache

from .data_store import DataStore, Retailer

SAFETY_DAYS = 3
PEER_PENETRATION_THRESHOLD = 0.40

CROSS_SELL_MAP = {
    "saffola gold replenishment": {"skus": ["P006", "P007"], "type": "replenishment_push"},
    "parachute 200 ml to 500 ml trade-up": {"skus": ["P001"], "type": "upsell_tradeup", "from": ["P002"]},
    "livon / set wet personal care cross-sell": {"skus": ["P012", "P013", "P014", "P015"], "type": "cross_sell"},
    "saffola oats cross-sell": {"skus": ["P009", "P010", "P011"], "type": "cross_sell"},
}


class Recommender:
    def __init__(self, store: DataStore):
        self.store = store

    # ---------------------------------------------------------- replenishment
    def replenishment(self, retailer_id: str, top_n: int = 5) -> list[dict]:
        r = self.store.retailer(retailer_id)
        recs = []
        for h in self.store.purchase_history(r.retailer_id):
            p = self.store.product(h.sku_id)
            stock = self.store.stock(r.distributor_id, h.sku_id)
            daily = h.avg_monthly_qty / 30.0
            cycle = r.purchase_frequency_days
            est_on_hand = max(0.0, h.last_qty - daily * h.days_since_last)
            need = daily * (cycle + SAFETY_DAYS) - est_on_hand
            model_qty = max(0.0, need)
            blended = 0.7 * model_qty + 0.3 * h.last_qty
            qty = max(p.moq, math.ceil(blended)) if blended > 0 else 0
            ceiling = max(2 * max(h.last_qty, h.prev_qty), p.moq)
            qty = min(qty, ceiling)
            due_ratio = h.days_since_last / cycle if cycle else 0
            stock_limited = False
            if qty > stock.available:
                stock_limited = True
                qty = stock.available
            reason = (
                f"Last ordered {h.last_qty} ({h.days_since_last} days ago, typical cycle {cycle} days); "
                f"sells ~{h.avg_monthly_qty:g}/month"
            )
            if stock_limited:
                reason += f"; capped to distributor stock {stock.available}"
            recs.append({
                "sku_id": p.sku_id,
                "product": p.name,
                "pack_size": p.pack_size,
                "last_order_qty": h.last_qty,
                "previous_order_qty": h.prev_qty,
                "avg_monthly_qty": h.avg_monthly_qty,
                "days_since_last_order": h.days_since_last,
                "due_ratio": round(due_ratio, 2),
                "is_due": due_ratio >= 0.8,
                "suggested_qty": int(qty),
                "unit_price_inr": p.price,
                "suggested_value_inr": round(qty * p.price, 2),
                "distributor_stock": stock.available,
                "stock_status": stock.status,
                "reason": reason,
                "_priority": due_ratio * max(1.0, qty * p.price),
            })
        recs = [x for x in recs if x["suggested_qty"] > 0 or x["distributor_stock"] == 0]
        recs.sort(key=lambda x: (x["distributor_stock"] > 0, x["_priority"]), reverse=True)
        for x in recs:
            x.pop("_priority", None)
        return recs[:top_n]

    # -------------------------------------------------------------- cross-sell
    @lru_cache(maxsize=64)
    def _peer_penetration(self, segment: str, outlet_type: str) -> tuple[tuple[str, float], ...]:
        peers = [r for r in self.store.retailers.values()
                 if r.segment == segment and r.outlet_type == outlet_type]
        if len(peers) < 3:
            peers = [r for r in self.store.retailers.values() if r.segment == segment]
        counts = Counter()
        for pr in peers:
            for sku in {h.sku_id for h in self.store.purchase_history(pr.retailer_id)}:
                counts[sku] += 1
        n = max(1, len(peers))
        return tuple(sorted(((sku, c / n) for sku, c in counts.items()), key=lambda x: -x[1]))

    def cross_sell(self, retailer_id: str, exclude_skus: set[str] | None = None, top_n: int = 2) -> list[dict]:
        r = self.store.retailer(retailer_id)
        exclude = set(exclude_skus or set())
        history = {h.sku_id: h for h in self.store.purchase_history(r.retailer_id)}
        cands: dict[str, dict] = {}

        def add(sku: str, score: float, kind: str, reason: str):
            if sku in exclude:
                return
            stock = self.store.stock(r.distributor_id, sku)
            if stock.available <= 0:
                return
            p = self.store.product(sku)
            if p.brand in r.preferred_brands:
                score += 0.5
                reason += f"; {p.brand} is one of the store's preferred brands"
            prev = cands.get(sku)
            if prev is None or prev["score"] < score:
                cands[sku] = {
                    "sku_id": sku, "product": p.name, "pack_size": p.pack_size,
                    "type": kind, "score": round(score, 2), "reason": reason,
                    "suggested_qty": None, "unit_price_inr": p.price,
                    "distributor_stock": stock.available,
                }

        # a. tagged opportunity
        opp = CROSS_SELL_MAP.get(r.cross_sell_opportunity.strip().lower())
        if opp:
            for sku in opp["skus"]:
                if opp["type"] == "upsell_tradeup":
                    src = [history[s] for s in opp.get("from", []) if s in history]
                    reason = "Trade-up: retailer buys Parachute 200 ml; 500 ml gives better value per ml"
                    add(sku, 3.0 if src else 2.0, "upsell", reason)
                elif opp["type"] == "replenishment_push":
                    reason = "Saffola Gold is flagged as a replenishment opportunity for this store"
                    add(sku, 3.0 if sku in history else 2.5, "replenishment", reason)
                else:
                    if sku in history:
                        continue
                    add(sku, 2.5, "cross_sell", f"Tagged opportunity: {r.cross_sell_opportunity}")

        # b. peer-based whitespace
        for sku, pen in self._peer_penetration(r.segment, r.outlet_type):
            if sku in history or pen < PEER_PENETRATION_THRESHOLD:
                continue
            add(sku, 1.0 + pen, "cross_sell",
                f"{int(pen * 100)}% of similar {r.segment.lower()} {r.outlet_type.lower()} outlets stock it; this store does not")

        out = sorted(cands.values(), key=lambda x: -x["score"])[:top_n]
        for c in out:
            # starter quantity: peer median monthly qty, half of it as a trial, >= MOQ
            peer_qtys = sorted(
                h.avg_monthly_qty for rr in self.store.retailers.values()
                if rr.segment == r.segment
                for h in self.store.purchase_history(rr.retailer_id) if h.sku_id == c["sku_id"]
            )
            if c["sku_id"] in history:
                base = history[c["sku_id"]].last_qty
            elif peer_qtys:
                base = max(1, math.ceil(peer_qtys[len(peer_qtys) // 2] / 2))
            else:
                base = 3
            p = self.store.product(c["sku_id"])
            c["suggested_qty"] = int(min(max(base, p.moq), c["distributor_stock"]))
        return out

    # ------------------------------------------------------------- substitutes
    def alternatives(self, retailer_id: str, sku_id: str, top_n: int = 2) -> list[dict]:
        """In-stock alternatives for an unavailable SKU (CS03): same product other pack,
        then same category & brand, then same category."""
        r = self.store.retailer(retailer_id)
        src = self.store.product(sku_id)
        scored = []
        for p in self.store.products.values():
            if p.sku_id == src.sku_id:
                continue
            stock = self.store.stock(r.distributor_id, p.sku_id)
            if stock.available <= 0:
                continue
            score = 0
            if p.name == src.name:
                score += 3
            if p.brand == src.brand:
                score += 1
            if p.category == src.category:
                score += 2
            if score >= 2:
                scored.append((score, p, stock.available))
        scored.sort(key=lambda x: -x[0])
        return [{
            "sku_id": p.sku_id, "product": p.name, "pack_size": p.pack_size,
            "unit_price_inr": p.price, "distributor_stock": avail,
            "why": "same product, different pack" if p.name == src.name else f"same category ({p.category})",
        } for _, p, avail in scored[:top_n]]


def retailer_summary(store: DataStore, r: Retailer) -> dict:
    hist = store.purchase_history(r.retailer_id)
    return {
        "retailer_id": r.retailer_id,
        "skus_bought": len(hist),
        "top_skus_by_volume": [
            {"sku_id": h.sku_id, "product": store.product(h.sku_id).display, "avg_monthly_qty": h.avg_monthly_qty}
            for h in sorted(hist, key=lambda x: -x.avg_monthly_qty * store.product(x.sku_id).price)[:5]
        ],
    }
