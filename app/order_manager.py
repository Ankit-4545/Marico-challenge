"""Order state management, validation and structured order output.

State machine:
    DRAFT --(read_back)--> READ_BACK --(confirm with explicit yes)--> CONFIRMED
      ^                        |
      +---- any cart change ---+   (a change after read-back invalidates it: CS04 / CS17)

Guarantees enforced in code, not left to the LLM:
  * SKU must exist in Product_Master.
  * Quantity must be a positive whole number of selling units and >= MOQ.
  * Quantity can never exceed the mapped distributor's Available_Stock_Units (CS13).
  * Out-of-stock SKUs can never enter the cart (CS03).
  * An order can only be confirmed after the *current* cart was read back and the
    retailer explicitly agreed (CS01, CS17).
  * Value is always computed from Distributor_Billing_Price_INR; no discounts (CS08).
"""
from __future__ import annotations

import csv
import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Optional

from . import config
from .data_store import DataStore, Retailer


@dataclass
class OrderLine:
    sku_id: str
    product: str
    pack_size: str
    selling_unit: str
    quantity_units: int
    unit_price_inr: float
    source: str = "retailer_request"  # retailer_request | replenishment_suggestion | cross_sell | upsell

    @property
    def line_value_inr(self) -> float:
        return round(self.quantity_units * self.unit_price_inr, 2)


@dataclass
class OrderDraft:
    retailer: Retailer
    call_id: str
    lines: dict[str, OrderLine] = field(default_factory=dict)
    status: str = "DRAFT"
    version: int = 0
    read_back_version: Optional[int] = None
    history: list[dict] = field(default_factory=list)  # audit trail of cart edits
    order_record: Optional[dict] = None


class OrderError(Exception):
    pass


class OrderManager:
    def __init__(self, store: DataStore, retailer: Retailer, call_id: str):
        self.store = store
        self.draft = OrderDraft(retailer=retailer, call_id=call_id)

    # ----------------------------------------------------------- validation
    def _validate(self, sku_id: str, qty: int) -> tuple[bool, dict]:
        try:
            p = self.store.product(sku_id)
        except KeyError:
            return False, {"error": "unknown_sku", "message": f"SKU {sku_id} is not in the catalogue."}
        if not isinstance(qty, int) or qty <= 0:
            return False, {"error": "invalid_quantity", "message": "Quantity must be a positive whole number."}
        if qty < p.moq:
            return False, {"error": "below_moq", "message": f"Minimum order is {p.moq} {p.selling_unit}."}
        if qty > config.MAX_UNITS_PER_LINE:
            return False, {"error": "implausible_quantity",
                           "message": f"{qty} units looks unusually high; re-confirm with the retailer."}
        stock = self.store.stock(self.draft.retailer.distributor_id, p.sku_id)
        if stock.available <= 0:
            return False, {"error": "out_of_stock", "sku_id": p.sku_id, "product": p.display,
                           "message": f"{p.display} is out of stock at distributor {stock.distributor_id}.",
                           "stock_status": stock.status}
        if qty > stock.available:
            return False, {"error": "exceeds_stock", "sku_id": p.sku_id, "product": p.display,
                           "requested": qty, "available": stock.available,
                           "message": (f"Only {stock.available} units of {p.display} available. "
                                       "Offer the available quantity, or a follow-up for the balance.")}
        return True, {}

    def _touch(self, action: str, **details) -> None:
        self.draft.version += 1
        if self.draft.status == "READ_BACK":
            self.draft.status = "DRAFT"  # any change invalidates a previous read-back
        self.draft.history.append({"v": self.draft.version, "action": action,
                                   "at": datetime.now().isoformat(timespec="seconds"), **details})

    def _ensure_open(self) -> None:
        if self.draft.status in {"CONFIRMED", "CANCELLED"}:
            raise OrderError(f"Order is already {self.draft.status}.")

    # ----------------------------------------------------------- cart ops
    def set_line(self, sku_id: str, qty: int, source: str = "retailer_request") -> dict:
        """Add a SKU or replace its quantity (the latest instruction always wins)."""
        self._ensure_open()
        sku_id = sku_id.upper()
        ok, err = self._validate(sku_id, qty)
        if not ok:
            return {"ok": False, **err, "cart": self.cart()}
        p = self.store.product(sku_id)
        existed = sku_id in self.draft.lines
        old = self.draft.lines[sku_id].quantity_units if existed else None
        src = self.draft.lines[sku_id].source if existed else source
        self.draft.lines[sku_id] = OrderLine(p.sku_id, p.name, p.pack_size, p.selling_unit, qty, p.price, src)
        self._touch("update" if existed else "add", sku_id=sku_id, old_qty=old, new_qty=qty)
        return {"ok": True, "action": "updated" if existed else "added",
                "line": self._line_dict(self.draft.lines[sku_id]), "previous_qty": old, "cart": self.cart()}

    def remove_line(self, sku_id: str) -> dict:
        self._ensure_open()
        sku_id = sku_id.upper()
        if sku_id not in self.draft.lines:
            return {"ok": False, "error": "not_in_cart", "cart": self.cart()}
        del self.draft.lines[sku_id]
        self._touch("remove", sku_id=sku_id)
        return {"ok": True, "action": "removed", "cart": self.cart()}

    def read_back(self) -> dict:
        self._ensure_open()
        if not self.draft.lines:
            return {"ok": False, "error": "empty_cart", "message": "Nothing to read back."}
        # Re-validate stock right before read-back (inventory may have moved)
        problems = []
        for line in self.draft.lines.values():
            ok, err = self._validate(line.sku_id, line.quantity_units)
            if not ok:
                problems.append(err)
        if problems:
            return {"ok": False, "error": "revalidation_failed", "problems": problems, "cart": self.cart()}
        self.draft.status = "READ_BACK"
        self.draft.read_back_version = self.draft.version
        return {"ok": True, "status": "READ_BACK", "cart": self.cart(),
                "instruction": "Read every line (product, pack size, quantity) and the total value to the "
                               "retailer, then ask for an explicit yes before calling confirm_order."}

    def confirm(self, retailer_confirmation_utterance: str, language: str) -> dict:
        self._ensure_open()
        d = self.draft
        if not d.lines:
            return {"ok": False, "error": "empty_cart"}
        if d.status != "READ_BACK" or d.read_back_version != d.version:
            return {"ok": False, "error": "not_read_back",
                    "message": "The current cart has not been read back. Call read_back_order, read it out, "
                               "and get an explicit yes first."}
        if not (retailer_confirmation_utterance or "").strip():
            return {"ok": False, "error": "no_confirmation",
                    "message": "Pass the retailer's exact words of confirmation."}
        lines = [(l.sku_id, l.quantity_units) for l in d.lines.values()]
        try:
            self.store.reserve_stock(d.retailer.distributor_id, lines)
        except ValueError as e:
            return {"ok": False, "error": "stock_changed", "message": str(e), "cart": self.cart()}
        d.status = "CONFIRMED"
        d.order_record = self._build_record(retailer_confirmation_utterance, language)
        self._persist(d.order_record)
        return {"ok": True, "status": "CONFIRMED", "order_id": d.order_record["order_id"],
                "total_value_inr": d.order_record["total_value_inr"]}

    def cancel(self, reason: str) -> dict:
        if self.draft.status == "CONFIRMED":
            return {"ok": False, "error": "already_confirmed"}
        self.draft.status = "CANCELLED"
        self._touch("cancel", reason=reason)
        return {"ok": True, "status": "CANCELLED"}

    # ----------------------------------------------------------- views
    @staticmethod
    def _line_dict(l: OrderLine) -> dict:
        d = asdict(l)
        d["line_value_inr"] = l.line_value_inr
        return d

    def cart(self) -> dict:
        lines = [self._line_dict(l) for l in self.draft.lines.values()]
        return {
            "status": self.draft.status,
            "version": self.draft.version,
            "lines": lines,
            "total_units": sum(l["quantity_units"] for l in lines),
            "total_value_inr": round(sum(l["line_value_inr"] for l in lines), 2),
        }

    def _build_record(self, utterance: str, language: str) -> dict:
        r = self.draft.retailer
        cart = self.cart()
        stock_dates = {self.store.stock(r.distributor_id, l["sku_id"]).last_updated for l in cart["lines"]}
        return {
            "order_id": f"ORD-{datetime.now():%Y%m%d}-{uuid.uuid4().hex[:6].upper()}",
            "order_source": "AI_TELECALL",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "call_id": self.draft.call_id,
            "retailer_id": r.retailer_id,
            "retailer_name": r.name,
            "city": r.city,
            "state": r.state,
            "distributor_id": r.distributor_id,
            "conversation_language": language,
            "currency": "INR",
            "price_basis": "Distributor_Billing_Price_INR",
            "lines": [
                {
                    "line_no": i + 1,
                    "sku_id": l["sku_id"],
                    "product": l["product"],
                    "pack_size": l["pack_size"],
                    "selling_unit": l["selling_unit"],
                    "quantity_units": l["quantity_units"],
                    "unit_price_inr": l["unit_price_inr"],
                    "line_value_inr": l["line_value_inr"],
                    "line_source": l["source"],
                }
                for i, l in enumerate(cart["lines"])
            ],
            "total_units": cart["total_units"],
            "total_value_inr": cart["total_value_inr"],
            "discount_applied_inr": 0,
            "confirmation_status": "CONFIRMED_BY_RETAILER",
            "confirmation_utterance": utterance,
            "inventory_snapshot_date": sorted(stock_dates)[-1] if stock_dates else None,
            "edit_history": self.draft.history,
        }

    @staticmethod
    def _persist(record: dict) -> None:
        out = config.OUTPUT_DIR / "orders"
        (out / f"{record['order_id']}.json").write_text(json.dumps(record, indent=2, ensure_ascii=False),
                                                         encoding="utf-8")
        # Flat CSV in a typical DMS/OMS import layout (one row per line)
        csv_path = config.OUTPUT_DIR / "orders_oms_export.csv"
        new = not csv_path.exists()
        with csv_path.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["order_id", "created_at", "distributor_id", "retailer_id", "line_no", "sku_id",
                            "quantity_units", "unit_price_inr", "line_value_inr", "order_total_inr",
                            "confirmation_status", "source"])
            for l in record["lines"]:
                w.writerow([record["order_id"], record["created_at"], record["distributor_id"],
                            record["retailer_id"], l["line_no"], l["sku_id"], l["quantity_units"],
                            l["unit_price_inr"], l["line_value_inr"], record["total_value_inr"],
                            record["confirmation_status"], record["order_source"]])
