# C. Business Logic: how the agent decides

Every decision below is implemented in code. Each recommendation the agent receives carries a plain-language `reason` it can say out loud ("you took 12 last time, 34 days ago").

## 1. When to call a retailer (`app/call_planner.py`)

**Hard filters (always applied):**
1. **Do-Not-Call:** retailers with `Do_Not_Call_Flag = Yes`, or who asked not to be called during a call, are never dialled. Three retailers in the data are flagged, including R001 Sharma Traders.
2. **Open complaint:** the retailer goes to a human sales rep, not an AI sales call.
3. **Calling window:** calls are only slotted inside `Preferred_Calling_Window`.
4. **Requested callbacks** are scheduled first, at the time the retailer agreed.

**Priority score (0–100):**

| Component | Weight | Definition |
|---|---|---|
| Replenishment urgency | 40% | Share of the retailer's monthly value in SKUs that are *due*: `Days_Since_Last_Order ≥ 0.8 × Purchase_Frequency_Days` |
| Value at stake | 30% | `Typical_Order_Value` relative to the highest in the base |
| Opportunity | 15% | Has a tagged cross-sell/upsell opportunity |
| Serviceability | 15% | Share of due SKUs the mapped distributor can actually fulfil now |

Serviceability is in the score so that we don't call a retailer whose distributor is out of everything they need. That call would waste the retailer's goodwill.

## 2. What products to recommend (`app/recommender.py → replenishment`)

For every SKU in the retailer's purchase history:

```
daily_rate   = Average_Monthly_Quantity / 30
est_on_hand  = max(0, Last_Order_Qty − daily_rate × Days_Since_Last_Order)
due_ratio    = Days_Since_Last_Order / Purchase_Frequency_Days
priority     = due_ratio × suggested line value
```

The agent opens with the 2–3 highest-priority SKUs that are **in stock at the retailer's mapped distributor**. Out-of-stock items are never suggested. If the retailer asks for one, the agent says it is unavailable and offers one relevant in-stock alternative: the same product in another pack, or the same category (CS03).

## 3. How much to recommend

```
cycle_need     = daily_rate × (Purchase_Frequency_Days + 3 safety days) − est_on_hand
suggested_qty  = ceil(0.7 × cycle_need + 0.3 × Last_Order_Qty)
                 ≥ MOQ
                 ≤ 2 × max(last, previous order)     (no unrealistic jumps)
                 ≤ distributor Available_Stock        (hard cap)
```

* The blend keeps the suggestion close to the retailer's habit: retailers trust "same as last time, plus a bit".
* The agent **quotes** the last quantity and **proposes** a number. The retailer decides.
* Quantities are always counted in selling units. Boxes and cartons are clarified, never converted, because the master data has no pack conversion.

## 4. When to cross-sell (`recommender.py → cross_sell`, tool `get_cross_sell_suggestion`)

**What:** the agent offers the highest-scoring in-stock idea that is not already in the cart.
1. **Tagged opportunity** from `Retailer_Preferences.Cross_Sell_Opportunity`:
   * "Saffola Gold replenishment" → P006/P007
   * "Parachute 200 ml → 500 ml trade-up" → P001 (better value per ml)
   * "Livon / Set Wet personal care cross-sell" → P012–P015 not yet bought
   * "Saffola Oats cross-sell" → P009–P011 not yet bought
2. **Peer whitespace:** SKUs stocked by ≥ 40% of outlets with the same segment and outlet type, which this store does not stock ("stores like yours sell it").
3. **Preferred-brand affinity** adds a small bonus.

The starter quantity is half the peer median monthly volume (a trial order), at least MOQ and at most stock.

**When:**
* Only **after** the core replenishment lines are captured.
* **At most one pitch per call.** The tool refuses a second one.
* **Never** after a complaint, callback request or escalation in the same call. The tool refuses there too.
* The pitch is one sentence with the reason. A "no" is accepted at once (CS14).

## 5. When to escalate to a human (`escalate_to_human`, `log_complaint`)

| Trigger | Action |
|---|---|
| Retailer asks for a person (CS10) | Escalate immediately, never obstruct |
| Discount, credit or scheme negotiation (CS08) | No discount is promised or applied (the order record carries `discount_applied_inr: 0`). Offer a sales-rep callback |
| Complaint about a previous order (CS06) | Acknowledge, capture details, log a complaint ticket. Escalate if follow-up is needed. Then gently ask if they still want today's order |
| Repeated misunderstanding or low ASR confidence | Ask the retailer to repeat. If it keeps failing, escalate |
| Legal, payment, quality or safety issues | Escalate |
| LLM/API failure | Fail-safe line in the retailer's language, high-urgency escalation, no half-finished order |

## 6. Other conversational policies
* **Identity first (CS15):** the agent does not mention products or history until the retailer confirms the shop. Purchase-history tools are **locked in code** until `verify_identity` passes. A wrong party hears nothing.
* **Busy (CS02):** the agent creates a callback task at the stated time and doesn't push.
* **Refusal (CS09):** the agent respects it. If the retailer says they are stocked up but shares market intel (CS19), it is logged as a `market_insight`.
* **Do-not-call (CS16):** the agent records it and the planner excludes the retailer immediately.
* **Order changes (CS04, CS17):** the latest quantity replaces the earlier one. Any change after the read-back invalidates it, and confirmation is blocked until the new full summary has been read back.
* **Stock limits (CS13):** the agent states the available quantity and offers to take that now plus a follow-up for the rest.

## 7. Data-quality handling (the data is deliberately imperfect)
* Numbers stored as text are coerced. Blank flags default safely (not DNC; stock 0).
* A missing distributor-SKU inventory row is treated as **0 stock** (never sell what you can't see).
* If language differs between sheets, Retailer_Master wins and the mismatch is logged.
* Duplicate history rows for the same retailer-SKU: the most recent is kept.
* The README states 100 inventory rows and 20 scenarios, but the workbook has 200 rows (10 distributors × 20 SKUs) and 19 scenarios. The code does not depend on those counts.
* Inconsistencies are listed in `GET /api/health → data_quality_notes`.
