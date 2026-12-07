"""Product discovery and SKU resolution.

Maps free-form retailer phrases ("Parachute small bottle", "nariyal tel 500",
"Saffola Gold 5 litre wala", "Livon") to catalogue SKUs and reports ambiguity
instead of guessing (CS12).
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from .data_store import DataStore, Product

BRAND_ALIASES = {
    "parachute": "Parachute", "parachut": "Parachute", "parashoot": "Parachute", "पैराशूट": "Parachute",
    "saffola": "Saffola", "safola": "Saffola", "saffolla": "Saffola", "सफोला": "Saffola", "सफ़ोला": "Saffola",
    "livon": "Livon", "liven": "Livon", "लिवॉन": "Livon", "लिवोन": "Livon",
    "set wet": "Set Wet", "setwet": "Set Wet", "सेट वेट": "Set Wet",
    "nihar": "Nihar", "nihaar": "Nihar", "निहार": "Nihar",
}
VARIANT_KEYWORDS = {
    "gold": "Gold", "active": "Active", "masala": "Masala Oats", "oats": "Oats", "honey": "Honey",
    "shahad": "Honey", "peanut": "Peanut Butter", "butter": "Peanut Butter", "serum": "Serum",
    "gel": "Hair Gel", "deo": "Deodorant", "deodorant": "Deodorant", "cream": "Hair Cream",
    "jasmine": "Jasmine", "chameli": "Jasmine", "aloe": "Aloe Vera", "advansed": "Advansed",
    "advanced": "Advansed", "coconut": "Coconut Oil", "nariyal": "Coconut Oil", "naariyal": "Coconut Oil",
    "tel": "Oil", "oil": "Oil",
}
SMALL_WORDS = {"small", "chhota", "chota", "chhoti", "choti", "chhotu", "mini", "छोटा", "छोटी"}
BIG_WORDS = {"big", "bada", "badi", "large", "bigger", "बड़ा", "बड़ी", "family"}
SIZE_WORDS = {
    "aadha litre": "500 ml", "adha litre": "500 ml", "half litre": "500 ml", "half liter": "500 ml",
    "aadha kilo": "500 g", "half kg": "500 g", "ek litre": "1 litre", "one litre": "1 litre",
    "paanch litre": "5 litre", "five litre": "5 litre", "ek kilo": "1 kg",
}


@dataclass
class Match:
    product: Product
    score: float


def _norm_pack(text: str) -> str | None:
    """Extract a pack size ("500 ml", "1 litre", "5 litre", "40 g", "1 kg") from text."""
    low = text.lower()
    for phrase, size in SIZE_WORDS.items():
        if phrase in low:
            return size
    m = re.search(r"(\d+(?:\.\d+)?)\s*(ml|l|ltr|litre|liter|lit|kg|g|gm|gram|grams)\b", low)
    if not m:
        return None
    n, u = m.group(1), m.group(2)
    n = n.rstrip("0").rstrip(".") if "." in n else n
    if u in {"l", "ltr", "litre", "liter", "lit"}:
        return f"{n} litre"
    if u in {"g", "gm", "gram", "grams"}:
        return f"{n} g"
    return f"{n} {u}"


class Catalog:
    def __init__(self, store: DataStore):
        self.store = store

    def search(self, query: str, limit: int = 6, history_skus: set[str] | None = None) -> dict:
        """Return candidate SKUs for a phrase with an ambiguity verdict.

        If the phrase is ambiguous but exactly one candidate is something this
        retailer regularly buys, resolve to it and flag `assumed_from_history`
        so the agent explicitly confirms it in the read-back.
        """
        result = self._search(query, limit)
        if result["status"] == "ambiguous" and history_skus:
            in_hist = [c for c in result["candidates"] if c["sku_id"] in history_skus]
            if len(in_hist) == 1:
                return {
                    "status": "resolved",
                    "assumed_from_history": True,
                    "note": "Phrase was ambiguous; picked the pack this retailer usually buys. "
                            "Mention the pack size explicitly so the retailer can correct it.",
                    "candidates": in_hist,
                    "other_options": [c for c in result["candidates"] if c["sku_id"] not in history_skus],
                }
        return result

    def _search(self, query: str, limit: int = 6) -> dict:
        q = (query or "").lower().strip()
        products = list(self.store.products.values())
        if not q:
            return {"status": "no_match", "candidates": []}

        # Exact SKU id
        m = re.search(r"\bp\d{3}\b", q)
        if m and m.group(0).upper() in self.store.products:
            return {"status": "resolved", "candidates": [self._card(self.store.products[m.group(0).upper()])]}

        brand = next((b for alias, b in BRAND_ALIASES.items() if alias in q), None)
        pack = _norm_pack(q)
        variants = {v for k, v in VARIANT_KEYWORDS.items() if re.search(rf"\b{re.escape(k)}\b", q)}
        wants_small = any(w in q.split() for w in SMALL_WORDS)
        wants_big = any(w in q.split() for w in BIG_WORDS)

        scored: list[Match] = []
        for p in products:
            score = 0.0
            name_l = p.name.lower()
            if brand:
                if p.brand != brand:
                    continue
                score += 3
            for v in variants:
                if v.lower() in name_l:
                    score += 2
            if pack:
                if p.pack_size.lower() == pack:
                    score += 4
                else:
                    score -= 1.5
            score += difflib.SequenceMatcher(None, q, f"{name_l} {p.pack_size.lower()}").ratio()
            if score > 0.6:
                scored.append(Match(p, score))

        if not scored:
            close = difflib.get_close_matches(q, [p.name.lower() for p in products], n=3, cutoff=0.4)
            scored = [Match(p, 0.5) for p in products if p.name.lower() in close]
        if not scored:
            return {"status": "no_match", "candidates": []}

        scored.sort(key=lambda m: m.score, reverse=True)

        # Variant filter: if a variant keyword was spoken, keep only products that contain it
        if variants:
            filt = [m for m in scored if any(v.lower() in m.product.name.lower() for v in variants)]
            scored = filt or scored

        # Only consider the top "family" (same product name) when the size is unspecified
        top = scored[0]
        if pack and top.product.pack_size.lower() == pack:
            same = [m for m in scored if m.product.pack_size.lower() == pack and abs(m.score - top.score) < 0.5]
            if len(same) == 1:
                return {"status": "resolved", "candidates": [self._card(top.product)]}
            if not variants:
                # "Parachute 200 ml" -> the core line, not Jasmine/Aloe variants, if exactly one core product
                core = [m for m in same if self._is_core(m.product)]
                if len(core) == 1:
                    return {"status": "resolved", "assumed_core_variant": True,
                            "note": "Assumed the regular variant; mention it in the read-back.",
                            "candidates": [self._card(core[0].product)],
                            "other_options": [self._card(m.product) for m in same if m is not core[0]]}
            return {"status": "ambiguous", "reason": "multiple products with that pack size",
                    "candidates": [self._card(m.product) for m in same[:limit]]}

        family = [m for m in scored if m.score >= top.score - 1.0]
        if wants_small or wants_big:
            fam_name = top.product.name
            fam = [m.product for m in family if m.product.name == fam_name] or [m.product for m in family]
            fam.sort(key=lambda p: p.pack_ml_or_g or 0)
            # "small bottle" across a brand with several products is still ambiguous
            names = {p.name for p in fam}
            pick = fam[0] if wants_small else fam[-1]
            if len(fam) == 1 or (len(names) == 1 and not wants_small and not wants_big):
                return {"status": "resolved", "candidates": [self._card(pick)]}
            return {
                "status": "ambiguous",
                "reason": "size word ('small'/'big') matches several pack sizes - confirm the exact pack",
                "suggested": self._card(pick),
                "candidates": [self._card(p) for p in fam[:limit]],
            }

        if len(family) == 1:
            return {"status": "resolved", "candidates": [self._card(top.product)]}
        return {
            "status": "ambiguous",
            "reason": "several SKUs match - confirm product and pack size",
            "candidates": [self._card(m.product) for m in family[:limit]],
        }

    @staticmethod
    def _is_core(p: Product) -> bool:
        """A 'plain' product line: no variant words beyond the generic category (e.g. Coconut Oil)."""
        generic = {"Coconut Oil", "Oil"}
        name = p.name.lower()
        return not any(v.lower() in name for v in set(VARIANT_KEYWORDS.values()) - generic)

    @staticmethod
    def _card(p: Product) -> dict:
        return {
            "sku_id": p.sku_id,
            "product": p.name,
            "pack_size": p.pack_size,
            "brand": p.brand,
            "category": p.category,
            "price_inr": p.price,
            "mrp_inr": p.mrp,
            "selling_unit": p.selling_unit,
            "moq_units": p.moq,
        }

    def card(self, sku_id: str) -> dict:
        return self._card(self.store.product(sku_id))
