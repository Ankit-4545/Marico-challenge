# AI-Powered General Trade Telecalling Agent (Marico Build Challenge)

A working prototype of an outbound AI sales agent that calls a General Trade retailer by voice. It speaks the retailer's language and confirms identity. It then recommends products using purchase history and checks distributor stock. It understands colloquial quantities, offers one relevant cross-sell, reads the order back and gets an explicit yes. Finally it produces a structured order record for the distributor's order management system. It also handles callbacks, complaints, discount requests, human escalation, wrong party and do-not-call.

**Deliverables**
| | |
|---|---|
| A. Working prototype | This repository (voice UI + API + CLI + automated scenario tests) |
| B. Architecture + scale roadmap | [docs/01_ARCHITECTURE.md](docs/01_ARCHITECTURE.md) |
| C. Business logic | [docs/02_BUSINESS_LOGIC.md](docs/02_BUSINESS_LOGIC.md) |
| D. Business impact | [docs/03_BUSINESS_IMPACT.md](docs/03_BUSINESS_IMPACT.md) |
| E. Future roadmap | [docs/04_ROADMAP.md](docs/04_ROADMAP.md) |
| Demo guide | [docs/05_DEMO_GUIDE.md](docs/05_DEMO_GUIDE.md) |

## Setup

Requires Python 3.10+ and Chrome or Edge (for browser speech recognition and synthesis).

```bash
cd Marico_challenge
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # adjust if needed

# Claude credentials, either:
ant auth login                  # browser sign-in (Claude Console account), or
export ANTHROPIC_API_KEY=sk-ant-...
```

The workbook `Marico_Synthetic_Data.xlsx` is read from the project root (`DATA_PATH` in `.env`).

## Run

```bash
# 1. Voice prototype (recommended)
uvicorn app.server:app --port 8000
#    open http://localhost:8000 in Chrome → pick a retailer from the call plan → "Start call" → talk

# 2. Text-mode call in the terminal (you play the retailer)
python cli.py plan                  # ranked call list: who, when, why
python cli.py insights R003         # recommendations for a retailer
python cli.py call R003 --trace     # live call; --trace prints the agent's tool calls

# 3. Unit tests for the deterministic business logic (no API calls)
pytest -q

# 4. End-to-end scenario tests: agent vs LLM-simulated retailer, CS01–CS19 + 6 surprise scenarios
python -m scripts.simulate_scenarios            # all (uses API credits)
python -m scripts.simulate_scenarios CS03 S5    # subset
#    → outputs/scenario_report.md / .json
```

## Outputs
| File | Contents |
|---|---|
| `outputs/orders/ORD-*.json` | Structured order record: retailer, distributor, SKUs, quantities, prices, value, confirmation, edit history |
| `outputs/orders_oms_export.csv` | Flat one-row-per-line export in a typical DMS/OMS import layout |
| `outputs/events.jsonl` | Callbacks, complaints, escalations, do-not-call, market insights |
| `outputs/calls/CALL-*.json` | Full call log: transcript, tool trace, outcome, languages, token usage |

## Project layout
```
app/
  config.py            settings (.env)
  data_store.py        Excel → cleaned typed data; stock reservation
  catalog.py           SKU resolution (aliases, Devanagari, pack sizes, ambiguity)
  quantity.py          colloquial quantity understanding (darjan, litre→packs, box → clarify)
  recommender.py       replenishment qty, cross-sell/upsell, substitutes
  call_planner.py      who/when to call (priority, windows, DNC, callbacks)
  order_manager.py     order state machine + validation + OMS payload
  crm.py               callbacks / complaints / escalations / DNC / insights
  agent/
    prompts.py         system prompt (static cached block + per-call context)
    tools.py           18 tools the LLM can call, all deterministic
    session.py         call session + Claude tool-use loop + fail-safe
  server.py            FastAPI endpoints + static UI
static/                browser voice client (Web Speech API STT/TTS)
cli.py                 terminal client
scripts/simulate_scenarios.py   automated scenario testing
tests/                 pytest unit tests
docs/                  deliverables B–E + demo guide
```

## Configuration (`.env`)
| Variable | Default | Notes |
|---|---|---|
| `AGENT_MODEL` | `claude-opus-5-5` | Any Claude model id |
| `AGENT_EFFORT` | `low` | `low` keeps voice turns fast; `medium`/`high` for more deliberate reasoning |
| `REPLY_SCRIPT` | `native` | `native` (Devanagari/Tamil script, best for TTS) or `roman` (Hinglish-style text) |
| `ALLOW_DNC_OVERRIDE` | `false` | Do-Not-Call retailers (e.g. R001) are blocked unless this is true **and** "override" is ticked |
| `ASR_CONFIDENCE_THRESHOLD` | `0.55` | Below this, the agent asks the retailer to repeat |
| `USE_REFUSAL_FALLBACK` | `true` | Server-side refusal fallback (beta). Set `false` if your SDK version rejects the `fallbacks` argument |

## Notes and assumptions
* Calls are simulated in the browser; no real outbound calls are made. Contact IDs are synthetic.
* Browser voices vary by OS. If a language voice (e.g. Odia, Assamese) is not installed, the UI falls back to a Hindi/English voice. Recognition still uses the right locale.
* R001 "Sharma Traders" (the retailer in the illustrative script) is flagged **Do-Not-Call** in the data, so the planner skips it and the agent refuses to call it by default. For the illustrative flow, use a Hindi-speaking retailer such as R002–R004, or enable the demo override.
* Order value always uses `Distributor_Billing_Price_INR`. MRP is quoted only if asked. No discounts are ever applied.
* Stock is reserved in memory when an order is confirmed, so later calls in the same server run see the reduced stock. Restart the server to reset.
