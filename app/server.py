"""HTTP API + static voice UI.

Run:  uvicorn app.server:app --reload --port 8000   then open http://localhost:8000
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config
from .agent.session import CallSession
from .call_planner import CallPlanner
from .catalog import Catalog
from .crm import CRM
from .data_store import get_store
from .recommender import Recommender

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="Marico AI Telecalling Agent", version="1.0")

store = get_store()
crm = CRM()
planner = CallPlanner(store, crm)
recommender = Recommender(store)
catalog = Catalog(store)

_sessions: dict[str, CallSession] = {}
_sessions_lock = threading.Lock()


class StartCall(BaseModel):
    retailer_id: str
    override_dnc: bool = False
    model: Optional[str] = None


class Utterance(BaseModel):
    text: str
    asr_confidence: Optional[float] = None


def _session(call_id: str) -> CallSession:
    s = _sessions.get(call_id)
    if not s:
        raise HTTPException(404, "Unknown call_id")
    return s


# ---------------------------------------------------------------- data APIs
@app.get("/api/health")
def health():
    return {"ok": True, "model": config.AGENT_MODEL, "retailers": len(store.retailers),
            "skus": len(store.products), "data_quality_notes": store.data_quality_notes[:50]}


@app.get("/api/retailers")
def retailers():
    return [
        {"retailer_id": r.retailer_id, "name": r.name, "city": r.city, "language": r.language,
         "segment": r.segment, "outlet_type": r.outlet_type, "distributor_id": r.distributor_id,
         "do_not_call": r.do_not_call or r.retailer_id in crm.dnc_set(),
         "calling_window": r.calling_window}
        for r in store.retailers.values()
    ]


@app.get("/api/retailers/{retailer_id}/insights")
def retailer_insights(retailer_id: str):
    try:
        r = store.retailer(retailer_id)
    except KeyError:
        raise HTTPException(404, "Unknown retailer")
    return {
        "retailer": r.__dict__,
        "priority": planner.score(r.retailer_id),
        "replenishment": recommender.replenishment(r.retailer_id, top_n=10),
        "cross_sell": recommender.cross_sell(r.retailer_id, top_n=3),
        "recent_events": crm.recent_for_retailer(r.retailer_id),
    }


@app.get("/api/products")
def products():
    return [catalog.card(sku) for sku in store.products]


@app.get("/api/products/search")
def product_search(q: str):
    return catalog.search(q)


@app.get("/api/call-plan")
def call_plan(limit: int = 100):
    return planner.plan(limit=limit)


@app.get("/api/scenarios")
def scenarios():
    return [s.__dict__ for s in store.scenarios]


@app.get("/api/orders")
def orders():
    out = []
    for p in sorted((config.OUTPUT_DIR / "orders").glob("*.json"), reverse=True):
        out.append(json.loads(p.read_text(encoding="utf-8")))
    return out


@app.get("/api/events")
def events():
    return crm.events[-200:]


# ---------------------------------------------------------------- call APIs
@app.post("/api/calls")
def start_call(body: StartCall):
    try:
        r = store.retailer(body.retailer_id)
    except KeyError:
        raise HTTPException(404, "Unknown retailer")
    if r.do_not_call or r.retailer_id in crm.dnc_set():
        if not (body.override_dnc and config.ALLOW_DNC_OVERRIDE):
            raise HTTPException(
                409,
                f"{r.name} ({r.retailer_id}) is flagged Do-Not-Call. The agent will not call this retailer. "
                "(For a demo only, set ALLOW_DNC_OVERRIDE=true and tick 'override'.)",
            )
    s = CallSession(store, crm, r, model=body.model)
    with _sessions_lock:
        _sessions[s.call_id] = s
    return s.start()


@app.post("/api/calls/{call_id}/utterance")
def utterance(call_id: str, body: Utterance):
    return _session(call_id).respond(body.text, body.asr_confidence)


@app.post("/api/calls/{call_id}/hangup")
def hangup(call_id: str):
    return _session(call_id).hang_up()


@app.get("/api/calls/{call_id}")
def call_state(call_id: str):
    return _session(call_id).state("")


# ---------------------------------------------------------------- UI
STATIC_DIR = config.BASE_DIR / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")
