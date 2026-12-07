# E. Future Roadmap: from prototype to production

## What the prototype already proves
End-to-end voice ordering in the retailer's language: identity check, history-led recommendations, stock-aware capture, colloquial quantities, one cross-sell, read-back and confirmation, structured order output, plus every exception path (busy, complaint, discount, human, wrong party, DNC, out of stock, stock limit, ambiguity, low ASR confidence).

## What production needs

### 1. Integration (weeks 0–8)
* **Live data instead of Excel:** retailer master and distributor mapping from the DMS/SFA, real-time distributor stock API, price lists and **schemes/discount engine** (so the agent can quote authorised schemes; today it correctly quotes none).
* **Order push:** POST the order record to the DMS/OMS with idempotency keys. Read back the distributor's acceptance and delivery date, and say it on the call.
* **Pack conversion master** (pieces per box/case per SKU), so "10 box" becomes resolvable instead of always clarified.
* **CRM/SFA:** callback tasks, complaint tickets and escalations go into the sales reps' existing tools.

### 2. Voice and telephony (weeks 4–12)
* Telephony provider with DLT registration, number masking, call recording and a consent capture flow.
* Streaming ASR/TTS with sub-second latency per turn, barge-in and endpointing tuned for noisy shop floors.
* Custom vocabulary or fine-tuning for SKU names, brand nicknames and regional number words. A pronunciation lexicon for TTS.
* Brand voice per language, plus a male/female persona choice per region.

### 3. Intelligence (months 2–6)
* **Demand forecasting** with seasonality, festivals, weather (e.g. coconut oil in winter) and scheme calendars, replacing the rule-based cycle estimate.
* **Learned pitch policy:** contextual bandits on which cross-sell to offer whom, optimising acceptance and retention without spamming.
* **Model tiering and evaluation:** a small model for routine turns, a larger model for complex ones. Automated regression suite (the scenario harness in `scripts/simulate_scenarios.py`, grown to hundreds of personas and dialects) run on every prompt or model change.
* Sentiment and frustration detection for early human handover.

### 4. Operations and governance
* **Supervisor console:** live call monitoring, whisper/takeover, QA sampling, outcome dashboards.
* **Guardrail monitoring:** alerts on any order without read-back, on stock-violation attempts and on discount mentions.
* **Privacy and compliance:** DPDP Act consent and retention policy, PII redaction in transcripts, TRAI calling-hour and DND checks, an audit trail per order (already present: `edit_history`, `confirmation_utterance`).
* **Security:** secrets in a vault, per-distributor data isolation, prompt-injection-resistant tool design (tools validate everything; the model has no raw DB access).

### 5. Scale-out (months 4–12)
See Architecture §3: stateless workers, Redis session state, Kafka events, tiered models, multi-carrier telephony, peak-window smoothing, target 5 lakh calls/day.

### 6. Channel expansion
* WhatsApp follow-up: an order summary after the call, and one-tap reorder for retailers who don't answer.
* Inbound calling: the retailer calls the same agent to place an order any time.
* Field-force assist: the same engine gives sales reps a "what to pitch at this outlet today" list.

## Success criteria to move from pilot to scale
| Gate | Threshold (proposal) |
|---|---|
| Order accuracy (no complaint about the AI-captured order) | ≥ 99% |
| Conversion vs human control | ≥ parity in pilot, +10% by scale |
| Escalation rate | ≤ 15% of connected calls |
| Retailer CSAT | ≥ human baseline |
| P95 turn latency | ≤ 1.5 s |
| Cost per order | ≤ 40% of human telecalling |
