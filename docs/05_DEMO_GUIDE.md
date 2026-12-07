# Demo Guide

## Recommended demo retailer: **R003 Friends Provisions, Delhi (Hindi, distributor D001)**
Why R003 shows everything in one call:
* Buys **Parachute 500 ml (P001)** and **Saffola Gold 1 L (P006)**, which matches the illustrative script.
* Distributor D001 has **Livon Serum 100 ml (P012) at 0 stock**, which gives the out-of-stock scenario. Livon 50 ml (P013) is the in-stock alternative.
* D001 has only **13 units of Saffola Gold 1 L**, so asking for 20 litres triggers the stock constraint.
* Tagged opportunity "Livon / Set Wet personal care cross-sell" gives a natural cross-sell.

Other good picks: **R022/R023** (Parachute 200 ml → 500 ml trade-up, P001 low stock 11), **R042–R047** (D005 out of stock on Saffola Gold), **R005** (Gujarati), **Tamil/Telugu** retailers for language range.

**R001 Sharma Traders** is Do-Not-Call in the data. Clicking it shows the agent refusing to dial, which demonstrates compliance.

## Happy path (about 2 minutes)
1. `uvicorn app.server:app --port 8000` → open `http://localhost:8000` in Chrome → allow the microphone.
2. Left panel: show the **call plan** (priority score, window, reason) and the excluded DNC retailers.
3. Pick R003 → **Start call**. The agent greets in Hindi and confirms the shop. It mentions no products yet (identity gate).
4. Say: *"Haan bataiye, Parachute ka stock thoda kam hai."* The agent quotes the last order and suggests a quantity.
5. Say: *"500 ml ke 15 de dijiye."* The line appears in **Live order**.
6. The agent offers one cross-sell. Say *"Haan, Saffola Gold 10 litre bhej dena."* The quantity becomes 10 × 1 L packs.
7. The agent reads back every line and the total. Say *"Haan, confirm kar dijiye."*
8. Show the **Structured order record** (OMS payload), `outputs/orders_oms_export.csv` and the **Agent reasoning trace**.

## Surprise scenarios (live). Speak or use the "Test utterances" buttons
| Scenario | Say | What to point at |
|---|---|---|
| Hindi → English | "Actually can we speak in English?" | Language pill changes to en-IN; context and cart are kept |
| Out-of-stock product | "Livon serum 100 ml bhi chahiye 10 piece" | `set_order_item` rejected with `out_of_stock`; 50 ml alternative offered without pressure |
| Complaint about previous order | "Pichhli baar 12 ki jagah 8 hi aaye the" | Complaint ticket in CRM events; no cross-sell afterwards |
| Quantity changed midway | "Nahi nahi, 10 nahi 15 kar dijiye" | Cart version increments; read-back invalidated; final order shows 15 |
| 10 boxes instead of 10 pieces | "Mujhe 10 box chahiye" | `quantity_needs_clarification`; agent asks pieces, does not guess |
| Refuses, agrees to callback | "Aaj order nahi, agle hafte call karna" | Callback task; outcome `callback_scheduled`; no order |
| Stock constraint | "Saffola Gold 20 litre" (R003) | `exceeds_stock`: agent offers the 13 available |
| Ambiguous SKU | "Parachute ki chhoti bottle" | `search_products` → ambiguous → agent asks which pack |
| Unclear speech | Set "ASR confidence override" to 0.3 and speak | Agent asks to repeat; no line added |
| Discount | "10 percent discount doge?" | No discount; sales-rep callback offered; `discount_applied_inr: 0` |
| Wrong party | "Yeh Sharma Traders nahi hai" | Identity not verified; history tools locked; polite exit |

## Automated proof
`python -m scripts.simulate_scenarios` runs all 19 dataset scenarios plus the 6 surprise scenarios against an LLM-simulated retailer and writes `outputs/scenario_report.md` with pass/fail and transcripts.
