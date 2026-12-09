# B. Product and Technology Architecture

## 1. Design principle

**The LLM handles the conversation. Code handles the business rules.**

A sales call needs two different skills:

| Concern | Owner | Why |
|---|---|---|
| Understanding Hinglish / regional speech, tone, objections, when to switch language, what to say next | **LLM (Google Gemini API)** | Open-ended, multilingual, contextual |
| SKU identity, stock, units, prices, order state, confirmation, privacy, do-not-call | **Deterministic Python services** exposed as tools | Must be correct every time, auditable, testable |

The model cannot invent a price, accept more than distributor stock, add an out-of-stock SKU, skip the read-back, or confirm an order without the retailer's explicit "yes". The code enforces each of these rules (`app/order_manager.py`), so they do not depend on the model following a prompt.

## 2. Prototype architecture

```mermaid
flowchart LR
    R(["Retailer"])

    subgraph B["Browser - simulated phone line"]
        STT["Speech-to-text<br/>Web Speech API<br/>hi-IN · ta-IN · te-IN · en-IN ..."]
        TTS["Text-to-speech<br/>locale switches live"]
        UI["Live panels<br/>cart · OMS payload · CRM events · tool trace"]
    end

    subgraph S["FastAPI server - app/server.py"]
        API["REST API<br/>/api/calls · /api/call-plan"]
        subgraph A["Agent - app/agent"]
            CS["CallSession<br/>tool-use loop · fail-safe"]
            TE["ToolExecutor<br/>18 tools · identity gate"]
        end
        subgraph D["Deterministic business services"]
            CAT["Catalog<br/>SKU resolution · ambiguity"]
            QTY["Quantity<br/>darjan · litre · box = clarify"]
            REC["Recommender<br/>replenish · cross-sell"]
            ORD["OrderManager<br/>state machine · validation"]
            PLN["CallPlanner<br/>who · when · why"]
            CRM["CRM log<br/>callback · complaint · DNC"]
        end
        DS[("DataStore<br/>cleaned data<br/>stock reservation")]
    end

    LLM{{"Google Gemini API<br/>gemini-3.5-flash"}}
    XL[/"Marico_Synthetic_Data.xlsx"/]

    subgraph O["outputs/"]
        O1["orders/ORD-*.json<br/>structured order"]
        O2["orders_oms_export.csv<br/>DMS/OMS import"]
        O3["events.jsonl<br/>CRM events"]
        O4["calls/CALL-*.json<br/>transcript · trace"]
    end

    R -- "speech" --> STT
    STT -- "text + ASR confidence" --> API
    API -- "reply + locale" --> TTS
    TTS -- "voice" --> R
    API --> UI
    API <--> CS
    CS <-->|prompt + tools, tool calls| LLM
    CS --> TE
    TE --> CAT & QTY & REC & ORD & CRM
    PLN --> API
    XL --> DS
    CAT & REC & ORD & PLN --> DS
    ORD --> O1 & O2
    CRM --> O3
    CS --> O4

    classDef ext fill:#fff4e0,stroke:#f5a623,color:#333
    classDef svc fill:#e8f0ff,stroke:#0b3d91,color:#0b2a66
    classDef out fill:#eaf7ee,stroke:#2e9e5b,color:#1d4d30
    class R,LLM,XL ext
    class CAT,QTY,REC,ORD,PLN,CRM svc
    class O1,O2,O3,O4 out
```

*Orange: external inputs (retailer, Gemini, workbook). Blue: deterministic services the agent calls as tools. Green: files written for downstream systems.*

### Components

| Layer | Prototype choice | Production choice |
|---|---|---|
| Voice interface | Browser mic + speaker (simulated call, as the brief requires) | SIP trunk / cloud telephony from an Indian provider that is TRAI/DLT compliant, with media streams over WebSocket |
| Speech-to-text | Web Speech API (Google ASR in Chrome), with per-utterance confidence | Streaming Indic ASR (e.g. Google Chirp, Sarvam, AI4Bharat IndicConformer fine-tuned on kirana vocabulary and SKU names) with endpointing |
| Text-to-speech | Web Speech synthesis, locale switched live | Streaming neural Indic TTS with a consistent brand voice per language |
| Language model | Google Gemini via its OpenAI-compatible Chat Completions endpoint (`gemini-3.5-flash` by default; any function-calling Gemini model is configurable). A refusal or API failure triggers the human-handover fallback | Tiered: a small fast model for routine turns, a larger model for complex turns (complaints, negotiation), with prompt caching |
| Conversation logic | Gemini function-calling loop. Rules sit in the system prompt and in tool guards. Identity gate locks history until verified | Same, with an explicit dialog-state record per call |
| Recommendation engine | Rules plus statistics over purchase history, preferences and peer penetration (`recommender.py`) | Adds demand forecasting (seasonality, festivals, schemes), propensity models and A/B tested pitch policies |
| Data integration | Excel → in-memory store; order JSON + CSV export; stock reserved on confirmation | Live APIs: DMS stock, retailer master, scheme engine; orders pushed to DMS/OMS; events to CRM/SFA |

### Why a manual tool loop on the Messages API
The agent runs in our own process. Order state, guardrails, latency and logging all stay under our control. That matters for voice: every turn must return quickly and every tool call must be auditable. The system prompt is split into a static, cacheable block and a short per-call block, which reduces cost and time to first token.

### How the agent understands
* **Language:** the call starts in `Preferred_Language` from Retailer_Master. If the retailer switches (CS05), the model calls `switch_language`. The server then changes the STT/TTS locale and the agent continues with the same order context.
* **Quantities:** `interpret_quantity` / `set_order_item` handle "pandrah", "ek darjan", "aadha darjan", "500 ml ke 15", "10 litre" (→ 10 × 1 L packs, or 2 × 5 L packs) and "same as last time". For "box/peti/carton" and vague amounts like "thoda zyada" it returns `needs_clarification` and never guesses (CS07, CS11).
* **Products:** `search_products` resolves brand aliases (Devanagari too), variants (gold/active/jasmine/serum/gel) and pack sizes. "Small bottle" or a missing size comes back as `ambiguous` (CS12). If exactly one of the candidates is a pack this retailer usually buys, the tool picks it and flags it, and the agent states the pack size in the read-back so the retailer can correct it.
* **Low ASR confidence:** turns below the threshold are tagged, and the agent asks the retailer to repeat before acting (CS18).

### One conversational turn, end to end

```mermaid
sequenceDiagram
    autonumber
    actor R as Retailer
    participant B as Browser STT / TTS
    participant S as FastAPI + CallSession
    participant C as Gemini
    participant T as Tools and services
    R->>B: "500 ml ke 15 de dijiye"
    B->>S: POST /utterance (text, asr_confidence)
    Note over S: If confidence is low, the turn is tagged and the agent asks to repeat
    S->>C: cached system prompt + history + 18 tool schemas
    C->>S: tool_call search_products "Parachute 500 ml"
    S->>T: Catalog.search
    T-->>S: resolved P001 · stock 134
    S->>C: tool message (result)
    C->>S: tool_call set_order_item P001, 15, piece
    S->>T: OrderManager.set_line - validate stock, MOQ, units
    T-->>S: ok · cart version 2
    S->>C: tool message (result)
    C-->>S: spoken reply text
    S-->>B: reply, locale, cart, events, tool trace
    B->>R: speaks reply in current language
```

### Call flow (conversation logic)

```mermaid
flowchart TD
    A(["Call connected"]) --> B["Greet in preferred language<br/>confirm shop and owner<br/>no product talk yet"]
    B --> C{"Right retailer?"}
    C -- "wrong party" --> W["Apologise, reveal nothing"] --> Z1(["end_call: wrong_party"])
    C -- "busy" --> CB["schedule_callback"] --> Z2(["end_call: callback_scheduled"])
    C -- "yes" --> P["verify_identity<br/>load profile + replenishment suggestions"]
    P --> OP["Open with 2-3 due SKUs<br/>quote last order, suggest quantity"]
    OP --> L["Retailer names product and quantity"]
    L --> S{"SKU clear?"}
    S -- "ambiguous" --> S1["Ask which pack size"] --> L
    S -- "resolved" --> K{"In stock?"}
    K -- "out of stock" --> K1["Say unavailable<br/>offer one in-stock alternative"] --> L
    K -- "short" --> K2["State available quantity<br/>offer that + follow-up"] --> L
    K -- "yes" --> Q{"Quantity clear?"}
    Q -- "box / vague / low ASR" --> Q1["Ask exact pieces or repeat"] --> L
    Q -- "yes" --> AD["set_order_item<br/>latest quantity wins"]
    AD --> M{"More items?"}
    M -- "yes" --> L
    M -- "no" --> X{"Cross-sell allowed?<br/>none pitched yet, no complaint"}
    X -- "yes" --> X1["One relevant pitch<br/>accept a no"] --> RB
    X -- "no" --> RB["read_back_order<br/>read every line + total"]
    RB --> Y{"Explicit yes?"}
    Y -- "changes something" --> L
    Y -- "declines" --> Z4(["end_call: declined"])
    Y -- "yes" --> CF["confirm_order<br/>reserve stock · write OMS record"] --> Z3(["Thank + end_call: order_placed"])

    subgraph ANY["Handled at any turn"]
        direction LR
        E1["Complaint<br/>log_complaint"]
        E2["Human or discount request<br/>escalate_to_human"]
        E3["Do not call<br/>set_do_not_call"]
        E4["Competitor or demand info<br/>log_market_insight"]
        E5["Language switch<br/>switch_language"]
    end

    classDef stop fill:#eaf7ee,stroke:#2e9e5b,color:#1d4d30
    classDef warn fill:#fdecea,stroke:#c0392b,color:#5a1d16
    class Z1,Z2,Z3,Z4 stop
    class E1,E2,E3,E4,E5 warn
```

### Order state machine (enforced in `app/order_manager.py`)

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> DRAFT : set_order_item / remove_order_item (validated - stock, MOQ, units)
    DRAFT --> READ_BACK : read_back_order (stock re-validated)
    READ_BACK --> DRAFT : any cart change invalidates the read-back
    READ_BACK --> CONFIRMED : confirm_order + retailer's explicit yes
    DRAFT --> CANCELLED : call ends unconfirmed
    READ_BACK --> CANCELLED : call ends unconfirmed
    CONFIRMED --> [*] : stock reserved, order JSON + OMS CSV written
    CANCELLED --> [*]
```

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

```mermaid
flowchart LR
    R(["Retailer phone"])

    subgraph PLAN["Planning"]
        SCH["Campaign scheduler<br/>due-ness · window · DNC · callbacks"]
    end

    subgraph VOICE["Voice edge"]
        DIAL["Dialer + telephony<br/>SIP trunks · multi-carrier · DLT"]
        MG["Media gateway<br/>WebSocket audio"]
        ASR["Streaming Indic ASR"]
        TTS["Streaming Indic TTS"]
    end

    subgraph CORE["Conversation core - autoscaled K8s"]
        CW["Conversation workers<br/>stateless"]
        RED[("Redis<br/>session state")]
        LLMG["LLM gateway<br/>caching · rate-limit pools · fallbacks"]
        SM["Small model<br/>routine turns"]
        LM["Large model<br/>complaints · negotiation · low confidence"]
    end

    subgraph BIZ["Business services"]
        CAT["Catalog"]
        STK["Live stock API"]
        PRC["Pricing / schemes"]
        RECO["Recommender"]
    end

    BUS[["Kafka event bus"]]

    subgraph SYS["Enterprise systems"]
        DMS["DMS / OMS<br/>orders"]
        CRMS["CRM / SFA<br/>tasks · escalations"]
        LAKE["Analytics lake"]
        SUP["Supervisor console<br/>monitor · takeover"]
    end

    SCH --> DIAL
    DIAL <--> R
    DIAL <--> MG
    MG --> ASR --> CW
    CW --> TTS --> MG
    CW <--> RED
    CW <--> LLMG
    LLMG --> SM & LM
    CW <--> CAT & STK & PRC & RECO
    CW --> BUS
    BUS --> DMS & CRMS & LAKE
    LAKE -.->|outcomes feed back| SCH & RECO
    SUP -.->|whisper / takeover| CW

    classDef ext fill:#fff4e0,stroke:#f5a623,color:#333
    classDef sys fill:#eaf7ee,stroke:#2e9e5b,color:#1d4d30
    class R ext
    class DMS,CRMS,LAKE,SUP sys
```

### Phases

```mermaid
flowchart LR
    P0["Phase 0 - Pilot<br/>1 distributor · 2 cities<br/>500 retailers/day"]
    P1["Phase 1 - Regional<br/>10 distributors<br/>20k/day"]
    P2["Phase 2 - Multi-state<br/>100k/day"]
    P3["Phase 3 - National<br/>5 lakh/day"]
    P0 -->|"telephony · live DMS stock · 100% QA"| P1
    P1 -->|"streaming ASR/TTS · latency under 1.2 s · supervisor console"| P2
    P2 -->|"model tiering · Redis/Kafka · carrier redundancy"| P3
    classDef ph fill:#e8f0ff,stroke:#0b3d91,color:#0b2a66
    class P0,P1,P2,P3 ph
```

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
