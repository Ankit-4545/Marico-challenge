# B. Product and Technology Architecture

## 1. Design principle

**The LLM handles the conversation. Code handles the business rules.**

A sales call needs two different skills:

| Concern | Owner | Why |
|---|---|---|
| Understanding Hinglish / regional speech, tone, objections, when to switch language, what to say next | **LLM (Claude)** | Open-ended, multilingual, contextual |
| SKU identity, stock, units, prices, order state, confirmation, privacy, do-not-call | **Deterministic Python services** exposed as tools | Must be correct every time, auditable, testable |

The model cannot invent a price, accept more than distributor stock, add an out-of-stock SKU, skip the read-back, or confirm an order without the retailer's explicit "yes". The code enforces each of these rules (`app/order_manager.py`), so they do not depend on the model following a prompt.

## 2. Prototype architecture

```
 ┌──────────────── Browser ("the phone line") ────────────────┐
 │  Web Speech API STT (hi-IN, ta-IN, te-IN, mr-IN, gu-IN,    │
 │  kn-IN, ml-IN, bn-IN, or-IN, as-IN, en-IN)                 │
 │  Web Speech TTS, barge-in, hands-free turn taking          │
 │  Live cart · OMS payload · CRM events · tool trace          │
 └───────────────┬────────────────────────────────────────────┘
                 │ REST (text + ASR confidence)
 ┌───────────────▼──────────────── FastAPI (app/server.py) ───┐
 │  CallSession (app/agent/session.py)                        │
 │   ├─ Claude Messages API, manual tool loop                 │
 │   │   system prompt = static rules (cached) + call context │
 │   └─ ToolExecutor (app/agent/tools.py) ── 18 tools         │
 │        │                                                   │
 │  ┌─────▼──────────── Deterministic services ────────────┐  │
 │  │ Catalog (SKU resolution, ambiguity)    catalog.py    │  │
 │  │ Quantity (colloquial / units)          quantity.py   │  │
 │  │ Recommender (replenish, cross-sell)    recommender.py│  │
 │  │ OrderManager (state machine, rules)    order_manager │  │
 │  │ CallPlanner (who/when)                 call_planner  │  │
 │  │ CRM (callbacks, complaints, DNC, ...)  crm.py        │  │
 │  └─────┬────────────────────────────────────────────────┘  │
 │  DataStore (Excel → typed, cleaned, in-memory; stock       │
 │  reserved on confirmation)               data_store.py     │
 └────────┬───────────────────────────────────────────────────┘
          │ writes
   outputs/orders/ORD-*.json      (structured order record)
   outputs/orders_oms_export.csv  (flat DMS/OMS import format)
   outputs/events.jsonl           (callbacks, complaints, escalations, DNC, insights)
   outputs/calls/CALL-*.json      (transcript, tool trace, outcome, tokens)
```

### Components

| Layer | Prototype choice | Production choice |
|---|---|---|
| Voice interface | Browser mic + speaker (simulated call, as the brief requires) | SIP trunk / cloud telephony from an Indian provider that is TRAI/DLT compliant, with media streams over WebSocket |
| Speech-to-text | Web Speech API (Google ASR in Chrome), with per-utterance confidence | Streaming Indic ASR (e.g. Google Chirp, Sarvam, AI4Bharat IndicConformer fine-tuned on kirana vocabulary and SKU names) with endpointing |
| Text-to-speech | Web Speech synthesis, locale switched live | Streaming neural Indic TTS with a consistent brand voice per language |
| Language model | Claude (`claude-opus-5-5` by default, effort `low` for voice latency; configurable) with server-side refusal fallback | Tiered: a small fast model for routine turns, a larger model for complex turns (complaints, negotiation), with prompt caching |
| Conversation logic | Claude tool-use loop. Rules sit in the system prompt and in tool guards. Identity gate locks history until verified | Same, with an explicit dialog-state record per call |
| Recommendation engine | Rules plus statistics over purchase history, preferences and peer penetration (`recommender.py`) | Adds demand forecasting (seasonality, festivals, schemes), propensity models and A/B tested pitch policies |
| Data integration | Excel → in-memory store; order JSON + CSV export; stock reserved on confirmation | Live APIs: DMS stock, retailer master, scheme engine; orders pushed to DMS/OMS; events to CRM/SFA |

### Why a manual tool loop on the Messages API
The agent runs in our own process. Order state, guardrails, latency and logging all stay under our control. That matters for voice: every turn must return quickly and every tool call must be auditable. The system prompt is split into a static, cacheable block and a short per-call block, which reduces cost and time to first token.

### How the agent understands
* **Language:** the call starts in `Preferred_Language` from Retailer_Master. If the retailer switches (CS05), the model calls `switch_language`. The server then changes the STT/TTS locale and the agent continues with the same order context.
* **Quantities:** `interpret_quantity` / `set_order_item` handle "pandrah", "ek darjan", "aadha darjan", "500 ml ke 15", "10 litre" (→ 10 × 1 L packs, or 2 × 5 L packs) and "same as last time". For "box/peti/carton" and vague amounts like "thoda zyada" it returns `needs_clarification` and never guesses (CS07, CS11).
* **Products:** `search_products` resolves brand aliases (Devanagari too), variants (gold/active/jasmine/serum/gel) and pack sizes. "Small bottle" or a missing size comes back as `ambiguous` (CS12). If exactly one of the candidates is a pack this retailer usually buys, the tool picks it and flags it, and the agent states the pack size in the read-back so the retailer can correct it.
* **Low ASR confidence:** turns below the threshold are tagged, and the agent asks the retailer to repeat before acting (CS18).

### Order record (OMS payload)
```json
{
  "order_id": "ORD-20261207-3F9A1C",
  "order_source": "AI_TELECALL",
  "call_id": "CALL-20261207-171502-AB12",
  "retailer_id": "R003", "distributor_id": "D001",
  "conversation_language": "Hindi",
  "lines": [{"line_no": 1, "sku_id": "P001", "product": "Parachute Coconut Oil", "pack_size": "500 ml",
             "quantity_units": 15, "unit_price_inr": 176.0, "line_value_inr": 2640.0,
             "line_source": "replenishment_suggestion"}],
  "total_units": 15, "total_value_inr": 2640.0, "discount_applied_inr": 0,
  "price_basis": "Distributor_Billing_Price_INR",
  "confirmation_status": "CONFIRMED_BY_RETAILER",
  "confirmation_utterance": "haan confirm kar dijiye",
  "inventory_snapshot_date": "2026-11-20",
  "edit_history": [{"v": 1, "action": "add", "new_qty": 10}, {"v": 2, "action": "update", "old_qty": 10, "new_qty": 15}]
}
```

## 3. Roadmap to scale: 5 lakh outlets called in a day

### Sizing
* 500,000 calls/day. Retailer calling windows run 10:00–19:00, and 40% of retailers prefer 17:00–19:00.
* Average call of about 2.5 min gives about 20,800 call-hours per day.
* The average is about 2,300 concurrent calls (500k × 2.5 min ÷ 540 min). The evening peak is about **5,000–6,000 concurrent calls**.
* LLM load: about 15 model turns per call gives 7.5 M model calls/day, with a peak around 400–500 requests per second.

### Target architecture

```
Campaign scheduler (call plan per retailer: due-ness, window, DNC, callbacks)
   → Dialer / telephony (SIP trunks, multiple Indian carriers, DLT-registered headers)
      → Media gateway (WebSocket audio) → Streaming ASR ─┐
                                                          ├→ Conversation workers (stateless, autoscaled K8s)
      ← Streaming TTS ←───────────────────────────────────┘     ├ LLM gateway (tiered models, caching, rate-limit pools, fallbacks)
                                                               ├ Session state: Redis
                                                               ├ Business services: catalog · stock · pricing/schemes · recommender
                                                               └ Event bus (Kafka) → DMS/OMS orders · CRM tasks · analytics lake
```

### Phases
| Phase | Scale | Key work |
|---|---|---|
| 0. Pilot | 1 distributor, 2 cities, 500 retailers/day | Telephony integration, live DMS stock API, human QA of 100% of calls, consent capture |
| 1. Regional | 10 distributors, 20k/day | Streaming ASR/TTS per language, latency budget < 1.2 s per turn, live supervisor console, prompt and policy A/B tests |
| 2. Multi-state | 100k/day | Tiered model routing, Redis/Kafka, autoscaling, carrier redundancy, per-language voice tuning, WhatsApp fallback for unanswered calls |
| 3. National | 5 lakh/day | Multi-region active-active, provisioned LLM throughput, call-window smoothing (spread non-urgent calls to off-peak), cost per order < target |

### Scale levers
* **Smart scheduling flattens the peak.** Callbacks and urgent replenishment go to the preferred window. Non-urgent calls go to shoulder hours. Retailers who are not due are skipped. Retailers who usually reorder on their own get a WhatsApp nudge instead of a call.
* **Model tiering.** Most turns ("haan", "15 kar do") are simple. A small model handles them, and the system escalates to a larger model on complaints, negotiation or low confidence.
* **Prompt caching.** The static system prompt and tool schemas are identical across calls, so they are cached.
* **Graceful degradation.** If the LLM times out, the call goes to a human queue with full context. It never ends in silence.
* **Compliance.** Follow TRAI commercial-communication rules (DND/consent, permitted hours), the DPDP Act 2023 (purpose limitation, retention), and call-recording disclosure. These must be confirmed with Marico Legal.
