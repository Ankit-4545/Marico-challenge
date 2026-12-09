# D. Business Impact Assessment

> The figures below are **illustrative planning assumptions**, built from the synthetic data where possible (average typical order value ≈ ₹6,300, average reorder cycle ≈ 18 days, 10 SKUs bought per retailer out of 20 offered). A controlled pilot should validate them (§6).

## 1. Where the value comes from

| Lever | Today (human telecalling) | With the AI agent | Mechanism in the prototype |
|---|---|---|---|
| **Calling productivity** | ~60–80 connected calls per telecaller per day; limited hours | Thousands of parallel calls; every retailer reached in their preferred window; automatic callbacks | Call planner, calling windows, callback tasks, no idle time |
| **Retailer engagement** | Transactional, often in a non-preferred language; same script for all | Native language, personalised ("12 pieces last time"), respectful of busy/DNC | Language adaptation, history-led opening, busy → callback, DNC respected |
| **Order conversion** | Calls at the wrong time, or before stock runs out | Called when SKUs are actually due, only for items the distributor can fulfil | Due-ness × serviceability scoring; stock-checked suggestions |
| **Average order value** | Order = whatever the retailer remembers | Suggests every due SKU with a quantity that fits the cycle, plus one relevant cross-sell or trade-up | Replenishment engine, 200 ml → 500 ml trade-up, peer whitespace |
| **Assortment penetration** | Retailers stock about half the range (10 of 20 SKUs in the data) | One targeted new-SKU trial per call where peers prove demand | Peer-penetration cross-sell, tagged opportunities |
| **Cost per order** | Telecaller salary + supervision ÷ orders | Telephony + speech + LLM cost ÷ orders; humans focus on escalations and complaints | Automated end-to-end capture; structured OMS payload, no re-keying |
| **Order accuracy** | Manual entry errors; wrong-quantity complaints | Read-back + explicit confirmation; stock and unit validation in code | Order state machine, box/litre clarification |
| **Market intelligence** | Rarely captured | Every competitor promotion, demand signal and complaint is structured data | `log_market_insight`, complaint tickets |

## 2. Illustrative uplift model (per 10,000 retailers per month)

| Metric | Baseline (assumed) | AI agent (target) | Driver |
|---|---|---|---|
| Retailers contacted per cycle | 60% | 95% | No capacity limit; windows and callbacks |
| Connect → order conversion | 35% | 45% | Called when due; personalised; fulfillable items only |
| Orders per month (≈1.7 cycles) | 3,570 | 7,270 | Reach × conversion |
| Average order value | ₹6,300 | ₹6,900 (+10%) | Full due list + one cross-sell/upsell, 20–25% acceptance |
| Active SKUs per outlet | 10.0 | 10.6 within 6 months | Trial orders from peer whitespace |
| Monthly GMV via channel | ₹2.25 Cr | ₹5.0 Cr | |

The biggest gain is **reach and timing**: contacting every outlet when they are due. Clever pitching adds less. The model is therefore robust even if the cross-sell assumptions turn out to be optimistic.

## 3. Cost per order (rough, to be validated)

| Item | Per 2.5-min call (estimate) |
|---|---|
| Telephony (outbound, India) | ₹1.0–1.5 |
| Streaming ASR + TTS (Indic) | ₹1.0–2.0 |
| LLM: prototype default (gpt-4.1, cached prompt prefix) | ≈ ₹12–16 |
| LLM: production tiered routing (small model for most turns) | ≈ ₹1–3 |
| **Total per call (production)** | **≈ ₹3–6.5** |
| **Cost per order** at 45% conversion | **≈ ₹7–15** |

For comparison, a human telecaller at about ₹25,000/month fully loaded, making 70 connected calls a day at 35% conversion, costs **about ₹45–50 per order**. The prototype runs a full-size model (gpt-4.1) for quality. Production economics depend on model tiering (Architecture §3).

## 4. Benefits beyond the order
* **Distributor:** cleaner order flow (structured payload), fewer wrong-quantity disputes, stock-aware demand.
* **Sales team:** reps stop doing routine order-taking and spend their time on escalations, new outlets and relationships. Every AI call leaves a transcript, outcome and reason.
* **Marico:** near-real-time secondary-sales signals, competitor activity by geography, measured cross-sell response by SKU and segment.

## 5. Risks and mitigations
| Risk | Mitigation |
|---|---|
| Retailers distrust a bot | Honest disclosure if asked, human handover on request, short calls, call in preferred language and window |
| Wrong orders | Code-enforced validation, mandatory read-back + explicit yes, edit history in the order record |
| Over-calling | Due-ness threshold, DNC respected instantly, frequency caps |
| Speech errors in noisy shops | Confidence-gated clarification, SKU disambiguation, confirmation read-back |
| Regulatory | Consent-based calling, TRAI rules, DPDP Act data handling, recording disclosure |

## 6. Pilot KPIs (A/B: AI vs human telecalling, matched distributors)
Connect rate · order conversion · average order value · lines per order · new-SKU trial rate · order accuracy (complaint rate per 100 orders) · cost per order · retailer CSAT (1-question IVR after the call) · escalation rate · average handle time.
