"""Deterministic quantity understanding.

Handles colloquial and multilingual expressions such as:
  "15", "fifteen", "pandrah", "ek darjan", "aadha darjan", "dedh darjan",
  "10 litre" (of a 1-litre or 5-litre pack), "2 boxes", "thoda zyada", "same as last time".

Design rule (from the challenge's scenarios CS07 / CS11):
  * Never guess. If a unit has no supplied conversion (box / carton / peti / case)
    or the amount is vague ("a few more"), return status=needs_clarification.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Optional

from .data_store import Product

# ---------------------------------------------------------------- vocabularies
NUMBER_WORDS: dict[str, float] = {
    # English
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "twenty five": 25, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
    # Hindi / Hinglish (romanised)
    "ek": 1, "do": 2, "teen": 3, "tin": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5,
    "chhe": 6, "che": 6, "chah": 6, "saat": 7, "sat": 7, "aath": 8, "aat": 8, "nau": 9,
    "das": 10, "dus": 10, "gyarah": 11, "barah": 12, "baarah": 12, "terah": 13, "chaudah": 14,
    "pandrah": 15, "pandra": 15, "solah": 16, "satrah": 17, "atharah": 18, "unnis": 19,
    "bees": 20, "bis": 20, "pachees": 25, "pachis": 25, "tees": 30, "tis": 30,
    "chalis": 40, "chaalis": 40, "pachas": 50, "pachaas": 50, "saath": 60, "sattar": 70,
    "assi": 80, "nabbe": 90, "sau": 100, "ek sau": 100,
    # Devanagari
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "छः": 6, "सात": 7,
    "आठ": 8, "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12, "तेरह": 13, "चौदह": 14,
    "पंद्रह": 15, "पन्द्रह": 15, "सोलह": 16, "सत्रह": 17, "अठारह": 18, "उन्नीस": 19,
    "बीस": 20, "पच्चीस": 25, "तीस": 30, "चालीस": 40, "पचास": 50, "सौ": 100,
    # fractions (multipliers applied to a following number / dozen)
    "aadha": 0.5, "adha": 0.5, "half": 0.5, "आधा": 0.5,
    "dedh": 1.5, "derh": 1.5, "डेढ़": 1.5,
    "dhai": 2.5, "dhaai": 2.5, "ढाई": 2.5,
}

DOZEN_WORDS = {"dozen", "dozens", "darjan", "darjon", "darzan", "दर्जन"}
PIECE_WORDS = {
    "piece", "pieces", "pc", "pcs", "nag", "unit", "units", "bottle", "bottles", "packet",
    "packets", "pack", "packs", "sachet", "sachets", "jar", "jars", "tube", "tubes",
    "can", "cans", "पीस", "बोतल", "पैकेट", "dabbi",
}
CONTAINER_WORDS = {
    "box", "boxes", "carton", "cartons", "case", "cases", "peti", "petti", "dabba", "dabbe",
    "crate", "crates", "outer", "outers", "पेटी", "डिब्बा", "डिब्बे", "बॉक्स", "कार्टन",
}
VOLUME_UNITS = {"litre": 1000, "liter": 1000, "litres": 1000, "liters": 1000, "ltr": 1000,
                "l": 1000, "ml": 1, "लीटर": 1000}
WEIGHT_UNITS = {"kg": 1000, "kilo": 1000, "kilos": 1000, "g": 1, "gm": 1, "gram": 1, "grams": 1,
                "किलो": 1000}
VAGUE_PHRASES = [
    "few", "some more", "a little more", "little more", "thoda", "thode", "kuch", "zyada",
    "jyada", "more than last", "bit more", "couple more", "same se zyada", "थोड़ा", "कुछ",
    "ज़्यादा", "ज्यादा", "as usual plus", "enough",
]
SAME_AS_LAST = ["same as last", "pichhli baar jitna", "pichli baar jitna", "last time jitna",
                "wahi", "same quantity", "utna hi", "same as before", "पिछली बार जितना", "उतना ही"]


@dataclass
class QuantityResult:
    status: str  # ok | needs_clarification
    units: Optional[int] = None
    interpretation: str = ""
    clarification_question_hint: str = ""

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, "")}


def _tokenise(text: str) -> list[str]:
    text = text.lower().replace(",", " ")
    text = re.sub(r"(\d)([a-zA-Zऀ-ॿ])", r"\1 \2", text)  # "10ltr" -> "10 ltr"
    return [t for t in re.split(r"\s+", text) if t]


def _extract_number(tokens: list[str]) -> tuple[Optional[float], Optional[str]]:
    """Return (number, following_token). Handles 'aadha darjan', 'dedh', digits, words."""
    joined = " ".join(tokens)
    m = re.search(r"(\d+(?:\.\d+)?)", joined)
    if m:
        num = float(m.group(1))
        after = joined[m.end():].strip().split(" ")
        return num, (after[0] if after and after[0] else None)
    # two-word numbers first ("twenty five", "ek sau")
    for i in range(len(tokens) - 1):
        pair = f"{tokens[i]} {tokens[i + 1]}"
        if pair in NUMBER_WORDS:
            nxt = tokens[i + 2] if i + 2 < len(tokens) else None
            return NUMBER_WORDS[pair], nxt
    for i, tok in enumerate(tokens):
        if tok in NUMBER_WORDS:
            val = NUMBER_WORDS[tok]
            nxt = tokens[i + 1] if i + 1 < len(tokens) else None
            # "do sau" etc.
            if nxt in {"sau", "hundred", "सौ"} and val < 10:
                return val * 100, (tokens[i + 2] if i + 2 < len(tokens) else None)
            return val, nxt
        if tok in DOZEN_WORDS:  # bare "dozen" / "ek darjan" handled above; "darjan" alone = 1
            return 1, tok
    return None, None


def interpret_quantity(
    text: str,
    product: Optional[Product] = None,
    last_order_qty: Optional[int] = None,
) -> QuantityResult:
    """Convert a spoken quantity phrase into sellable units for `product`."""
    raw = (text or "").strip()
    low = raw.lower()
    if not raw:
        return QuantityResult("needs_clarification", clarification_question_hint="Ask how many pieces.")

    tokens = _tokenise(raw)
    token_set = set(tokens)

    # 1. "same as last time"
    if any(p in low for p in SAME_AS_LAST) and not any(v in low for v in ("zyada", "more", "jyada", "kam", "less")):
        if last_order_qty:
            return QuantityResult("ok", int(last_order_qty), f"same as last order = {last_order_qty} units")
        return QuantityResult("needs_clarification",
                              clarification_question_hint="No previous order on record; ask for an exact number.")

    number, following = _extract_number(tokens)

    # 2. Vague relative amounts without a number -> clarify (CS11)
    if number is None and any(p in low for p in VAGUE_PHRASES):
        hint = "Ask for an exact number of pieces"
        if last_order_qty:
            hint += f" (last order was {last_order_qty})"
        return QuantityResult("needs_clarification", clarification_question_hint=hint + ".")
    relative = any(p in low for p in ("more than", "less than", "zyada", "jyada", "extra", " kam", "fewer"))
    if number is not None and relative:
        # e.g. "last time se 5 zyada" - compute a candidate but make the agent confirm the total.
        hint = "Relative quantity - confirm the exact total with the retailer before adding."
        if last_order_qty:
            hint += f" (last order {last_order_qty}; '+{number:g}' would be {last_order_qty + number:g})"
        return QuantityResult("needs_clarification", clarification_question_hint=hint)

    if number is None:
        return QuantityResult("needs_clarification",
                              clarification_question_hint="Could not hear a number; ask the retailer to repeat the quantity.")

    # 3. Containers: box / carton / peti -> no conversion supplied (CS07)
    if token_set & CONTAINER_WORDS:
        return QuantityResult(
            "needs_clarification",
            interpretation=f"{number:g} box/carton - no box-to-piece conversion in master data",
            clarification_question_hint=(
                "Do not guess a box size. Ask how many pieces they want in total "
                "(or how many pieces are in one box for them)."
            ),
        )

    # 4. Dozens
    if token_set & DOZEN_WORDS:
        units = number * 12
        if units != int(units):
            return QuantityResult("needs_clarification", clarification_question_hint="Confirm the exact piece count.")
        return QuantityResult("ok", int(units), f"{number:g} dozen = {int(units)} pieces")

    # 5. Volume / weight expressed in litres / kg -> convert using pack size
    vol_unit = next((t for t in tokens if t in VOLUME_UNITS), None)
    wt_unit = next((t for t in tokens if t in WEIGHT_UNITS), None)
    unit_factor = VOLUME_UNITS.get(vol_unit) if vol_unit else (WEIGHT_UNITS.get(wt_unit) if wt_unit else None)
    if unit_factor is not None:
        # Guard: "500 ml ke 15" -> number refers to the pack size, not the quantity.
        if product is not None and product.pack_ml_or_g and abs(number * unit_factor - product.pack_ml_or_g) < 1e-6 \
                and following in (vol_unit, wt_unit):
            # the phrase is naming the pack size; look for a second number
            rest = re.sub(r"\d+(?:\.\d+)?\s*" + re.escape(following or ""), "", low, count=1)
            second, _ = _extract_number(_tokenise(rest))
            if second is not None and second == int(second) and second > 0:
                return QuantityResult("ok", int(second), f"{int(second)} pieces of {product.pack_size}")
            return QuantityResult("needs_clarification",
                                  clarification_question_hint=f"Ask how many {product.pack_size} pieces.")
        if product is None or not product.pack_ml_or_g:
            return QuantityResult("needs_clarification",
                                  clarification_question_hint="Confirm the pack size first, then the number of packs.")
        total = number * unit_factor
        packs = total / product.pack_ml_or_g
        if abs(packs - round(packs)) > 1e-6 or packs <= 0:
            return QuantityResult(
                "needs_clarification",
                interpretation=f"{number:g} {vol_unit or wt_unit} is not a whole number of {product.pack_size} packs",
                clarification_question_hint=f"Ask how many {product.pack_size} packs they want.",
            )
        return QuantityResult("ok", int(round(packs)),
                              f"{number:g} {vol_unit or wt_unit} = {int(round(packs))} x {product.pack_size}")

    # 6. Plain count (pieces)
    if number != int(number) or number <= 0:
        return QuantityResult("needs_clarification", clarification_question_hint="Confirm a whole number of pieces.")
    return QuantityResult("ok", int(number), f"{int(number)} pieces")


def normalise_unit_quantity(quantity: float, unit: str, product: Product) -> QuantityResult:
    """Used by add/update order tools where the LLM supplies (quantity, unit)."""
    unit = (unit or "piece").strip().lower()
    if unit in PIECE_WORDS or unit in {product.selling_unit.lower(), "1-litre pack", "5-litre pack"}:
        if quantity != int(quantity) or quantity <= 0:
            return QuantityResult("needs_clarification", clarification_question_hint="Need a whole positive number.")
        return QuantityResult("ok", int(quantity), f"{int(quantity)} {product.selling_unit}")
    factor = VOLUME_UNITS.get(unit) or WEIGHT_UNITS.get(unit)
    if factor and product.pack_ml_or_g:
        packs = quantity * factor / product.pack_ml_or_g
        if packs > 0 and abs(packs - round(packs)) < 1e-6:
            return QuantityResult("ok", int(round(packs)), f"{quantity:g} {unit} = {int(round(packs))} x {product.pack_size}")
        return QuantityResult("needs_clarification",
                              interpretation=f"{quantity:g} {unit} is not a whole number of {product.pack_size} packs",
                              clarification_question_hint=f"Ask how many {product.pack_size} packs they want.")
    return interpret_quantity(f"{quantity:g} {unit}", product)
