"""Loads the synthetic workbook into typed, cleaned, in-memory structures.

The workbook is intentionally "imperfect" (README says 100 inventory rows but there
are 200; it says 20 scenarios but 19 are present; languages may differ between
sheets; numbers may be stored as text).  Everything is normalised here so the rest
of the system can trust the data.

Inventory is held in memory and decremented when an order is confirmed, so that
later calls in the same run see the reduced stock (a simple soft reservation).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import pandas as pd

from . import config


@dataclass
class Retailer:
    retailer_id: str
    name: str
    city: str
    state: str
    language: str
    outlet_type: str
    segment: str
    distributor_id: str
    contact_id: str
    est_monthly_sales: float
    # from Retailer_Preferences
    calling_window: str = "10:00-19:00"
    preferred_brands: list[str] = field(default_factory=list)
    purchase_frequency_days: int = 30
    typical_order_value: float = 0.0
    cross_sell_opportunity: str = "No clear opportunity"
    do_not_call: bool = False


@dataclass
class Product:
    sku_id: str
    brand: str
    name: str
    pack_size: str
    category: str
    mrp: float
    price: float  # distributor billing price (used for order value)
    selling_unit: str
    moq: int

    @property
    def display(self) -> str:
        return f"{self.name} {self.pack_size}"

    @property
    def pack_ml_or_g(self) -> Optional[float]:
        """Pack size normalised to ml or g (1 litre -> 1000)."""
        s = self.pack_size.lower().replace(" ", "")
        try:
            if s.endswith("ml"):
                return float(s[:-2])
            if s.endswith("litre") or s.endswith("liter"):
                return float(s[:-5]) * 1000
            if s.endswith("l"):
                return float(s[:-1]) * 1000
            if s.endswith("kg"):
                return float(s[:-2]) * 1000
            if s.endswith("g"):
                return float(s[:-1])
        except ValueError:
            return None
        return None


@dataclass
class PurchaseRecord:
    transaction_id: str
    retailer_id: str
    sku_id: str
    order_date: str
    last_qty: int
    prev_qty: int
    avg_monthly_qty: float
    days_since_last: int


@dataclass
class StockRecord:
    distributor_id: str
    sku_id: str
    available: int
    status: str
    last_updated: str


@dataclass
class Scenario:
    scenario_id: str
    name: str
    setup: str
    expected: str
    pass_criteria: str


def _s(v) -> str:
    return "" if pd.isna(v) else str(v).strip()


def _i(v, default: int = 0) -> int:
    try:
        if pd.isna(v):
            return default
        return int(round(float(v)))
    except (TypeError, ValueError):
        return default


def _f(v, default: float = 0.0) -> float:
    try:
        if pd.isna(v):
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _stock_status(qty: int) -> str:
    if qty <= 0:
        return "Out of stock"
    if qty <= 15:
        return "Low stock"
    return "Available"


class DataStore:
    def __init__(self, path: Path | str = config.DATA_PATH):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.retailers: dict[str, Retailer] = {}
        self.products: dict[str, Product] = {}
        self.history: dict[str, list[PurchaseRecord]] = {}
        self.inventory: dict[tuple[str, str], StockRecord] = {}
        self.scenarios: list[Scenario] = []
        self.data_quality_notes: list[str] = []
        self._load()

    # ------------------------------------------------------------------ loading
    def _load(self) -> None:
        if not self.path.exists():
            raise FileNotFoundError(
                f"Synthetic workbook not found at {self.path}. Set DATA_PATH in .env."
            )
        sheets = pd.read_excel(self.path, sheet_name=None, dtype=object)
        sheets = {k.strip(): v for k, v in sheets.items()}

        for _, r in sheets["Product_Master"].iterrows():
            sku = _s(r["SKU_ID"]).upper()
            if not sku:
                continue
            self.products[sku] = Product(
                sku_id=sku,
                brand=_s(r["Brand"]),
                name=_s(r["Product_Name"]),
                pack_size=_s(r["Pack_Size"]),
                category=_s(r["Category"]),
                mrp=_f(r["MRP_INR"]),
                price=_f(r["Distributor_Billing_Price_INR"]),
                selling_unit=_s(r["Selling_Unit"]) or "piece",
                moq=max(1, _i(r.get("MOQ_Units"), 1)),
            )

        for _, r in sheets["Retailer_Master"].iterrows():
            rid = _s(r["Retailer_ID"]).upper()
            if not rid:
                continue
            self.retailers[rid] = Retailer(
                retailer_id=rid,
                name=_s(r["Retailer_Name"]),
                city=_s(r["City"]),
                state=_s(r["State"]),
                language=_s(r["Preferred_Language"]) or "Hindi",
                outlet_type=_s(r["Outlet_Type"]),
                segment=_s(r["Retailer_Segment"]),
                distributor_id=_s(r["Distributor_ID"]).upper(),
                contact_id=_s(r["Synthetic_Contact_ID"]),
                est_monthly_sales=_f(r["Estimated_Monthly_Sales_INR"]),
            )

        for _, r in sheets["Retailer_Preferences"].iterrows():
            rid = _s(r["Retailer_ID"]).upper()
            ret = self.retailers.get(rid)
            if not ret:
                self.data_quality_notes.append(f"Preference row for unknown retailer {rid} ignored")
                continue
            pref_lang = _s(r.get("Preferred_Language"))
            if pref_lang and pref_lang != ret.language:
                self.data_quality_notes.append(
                    f"{rid}: language differs between sheets ({ret.language} vs {pref_lang}); "
                    "using Retailer_Master"
                )
            ret.calling_window = _s(r["Preferred_Calling_Window"]) or ret.calling_window
            ret.preferred_brands = [b.strip() for b in _s(r["Preferred_Brands"]).split(",") if b.strip()]
            ret.purchase_frequency_days = max(1, _i(r["Purchase_Frequency_Days"], 30))
            ret.typical_order_value = _f(r["Typical_Order_Value_INR"])
            ret.cross_sell_opportunity = _s(r["Cross_Sell_Opportunity"]) or "No clear opportunity"
            ret.do_not_call = _s(r["Do_Not_Call_Flag"]).lower() in {"yes", "y", "true", "1"}

        for _, r in sheets["Purchase_History"].iterrows():
            rid = _s(r["Retailer_ID"]).upper()
            sku = _s(r["SKU_ID"]).upper()
            if rid not in self.retailers or sku not in self.products:
                self.data_quality_notes.append(f"History row {_s(r['Transaction_ID'])} has unknown retailer/SKU")
                continue
            od = r["Order_Date"]
            od = od.strftime("%Y-%m-%d") if hasattr(od, "strftime") else _s(od)
            self.history.setdefault(rid, []).append(
                PurchaseRecord(
                    transaction_id=_s(r["Transaction_ID"]),
                    retailer_id=rid,
                    sku_id=sku,
                    order_date=od,
                    last_qty=_i(r["Last_Order_Quantity_Units"]),
                    prev_qty=_i(r["Previous_Order_Quantity_Units"]),
                    avg_monthly_qty=_f(r["Average_Monthly_Quantity_Units"]),
                    days_since_last=_i(r["Days_Since_Last_Order"]),
                )
            )
        # If a retailer has several rows for the same SKU keep the most recent one
        for rid, rows in self.history.items():
            latest: dict[str, PurchaseRecord] = {}
            for rec in rows:
                cur = latest.get(rec.sku_id)
                if cur is None or rec.days_since_last < cur.days_since_last:
                    latest[rec.sku_id] = rec
            if len(latest) != len(rows):
                self.data_quality_notes.append(f"{rid}: duplicate SKU history rows collapsed")
            self.history[rid] = sorted(latest.values(), key=lambda x: x.sku_id)

        for _, r in sheets["Distributor_Inventory"].iterrows():
            did = _s(r["Distributor_ID"]).upper()
            sku = _s(r["SKU_ID"]).upper()
            if not did or not sku:
                continue
            qty = max(0, _i(r["Available_Stock_Units"]))
            lu = r["Last_Updated"]
            lu = lu.strftime("%Y-%m-%d") if hasattr(lu, "strftime") else _s(lu)
            status = _s(r["Stock_Status"]) or _stock_status(qty)
            if qty == 0 and status.lower() != "out of stock":
                self.data_quality_notes.append(f"{did}/{sku}: zero stock but status '{status}' - treated as Out of stock")
                status = "Out of stock"
            self.inventory[(did, sku)] = StockRecord(did, sku, qty, status, lu)

        if "Call_Scenarios" in sheets:
            for _, r in sheets["Call_Scenarios"].iterrows():
                sid = _s(r["Scenario_ID"])
                if sid:
                    self.scenarios.append(
                        Scenario(sid, _s(r["Scenario_Name"]), _s(r["Retailer_Statement_or_Setup"]),
                                 _s(r["Expected_Agent_Behaviour"]), _s(r["Pass_Criteria"]))
                    )

    # ---------------------------------------------------------------- accessors
    def retailer(self, retailer_id: str) -> Retailer:
        rid = retailer_id.strip().upper()
        if rid not in self.retailers:
            raise KeyError(f"Unknown retailer {retailer_id}")
        return self.retailers[rid]

    def product(self, sku_id: str) -> Product:
        sku = sku_id.strip().upper()
        if sku not in self.products:
            raise KeyError(f"Unknown SKU {sku_id}")
        return self.products[sku]

    def purchase_history(self, retailer_id: str) -> list[PurchaseRecord]:
        return list(self.history.get(retailer_id.upper(), []))

    def stock(self, distributor_id: str, sku_id: str) -> StockRecord:
        """Stock for a distributor-SKU pair. Missing rows are treated as zero stock
        (we never sell what we cannot see)."""
        with self._lock:
            rec = self.inventory.get((distributor_id.upper(), sku_id.upper()))
            if rec is None:
                return StockRecord(distributor_id, sku_id, 0, "Not stocked", "n/a")
            return rec

    def reserve_stock(self, distributor_id: str, lines: list[tuple[str, int]]) -> None:
        """Atomically decrement stock for a confirmed order. Raises if insufficient."""
        with self._lock:
            for sku, qty in lines:
                if self.stock(distributor_id, sku).available < qty:
                    raise ValueError(f"Insufficient stock for {sku} at {distributor_id}")
            for sku, qty in lines:
                rec = self.inventory[(distributor_id.upper(), sku.upper())]
                rec.available -= qty
                rec.status = _stock_status(rec.available)


_store: Optional[DataStore] = None
_store_lock = threading.Lock()


def get_store() -> DataStore:
    global _store
    with _store_lock:
        if _store is None:
            _store = DataStore()
        return _store
