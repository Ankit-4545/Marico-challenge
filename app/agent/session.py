"""A single outbound call: state + the Claude tool-use loop.

Uses the Anthropic Messages API with a manual tool loop (we host the loop so
that order state, guardrails and logging stay in our process and latency stays
predictable for voice).
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Optional

import anthropic

from .. import config
from ..catalog import Catalog
from ..crm import CRM
from ..data_store import DataStore, Retailer
from ..order_manager import OrderManager
from ..recommender import Recommender
from .prompts import STATIC_PROMPT, call_context
from .tools import TOOLS, ToolExecutor

log = logging.getLogger("marico.agent")

# Models that accept the server-side refusal fallback parameter
_FALLBACK_MODELS = ("claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5")

_client: Optional[anthropic.Anthropic] = None


def get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        # Credentials: ANTHROPIC_API_KEY or an `ant auth login` profile. Short timeout for voice.
        _client = anthropic.Anthropic(timeout=60.0, max_retries=2)
    return _client


CALL_CONNECTED = "[CALL CONNECTED - the retailer has picked up the phone and said 'Hello?'. Open the call.]"
FALLBACK_LINE = {
    "Hindi": "माफ़ कीजिए, लाइन में थोड़ी दिक्कत है। हमारे सेल्स प्रतिनिधि आपको जल्दी कॉल करेंगे। धन्यवाद!",
    "English": "Sorry, I'm having trouble on the line. Our sales representative will call you back shortly. Thank you!",
}


class CallSession:
    def __init__(self, store: DataStore, crm: CRM, retailer: Retailer, model: str | None = None):
        self.store = store
        self.crm = crm
        self.retailer = retailer
        self.catalog = Catalog(store)
        self.recommender = Recommender(store)
        self.call_id = f"CALL-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4].upper()}"
        self.orders = OrderManager(store, retailer, self.call_id)
        self.model = model or config.AGENT_MODEL
        self.language = retailer.language if retailer.language in config.LANGUAGE_LOCALES else "Hindi"
        self.identity_verified = False
        self.speaker_role = "unknown"
        self.cross_sell_pitched = 0
        self.language_switches: list[dict] = []
        self.ended = False
        self.outcome: Optional[str] = None
        self.summary = ""
        self.turn_count = 0
        self.started_at = time.time()
        self.messages: list[dict] = []  # API conversation (append-only)
        self.transcript: list[dict] = []  # human-readable
        self.tool_trace: list[dict] = []
        self.usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0}
        self.lock = threading.Lock()
        self.executor = ToolExecutor(self)

    # --------------------------------------------------------------- helpers
    @property
    def locale(self) -> str:
        return config.LANGUAGE_LOCALES.get(self.language, "hi-IN")

    def log_event(self, event_type: str, **payload) -> dict:
        return self.crm.log(event_type, self.retailer.retailer_id, self.call_id, **payload)

    def has_event(self, event_type: str) -> bool:
        return any(e["event_type"] == event_type for e in self.crm.for_call(self.call_id))

    def _system(self) -> list[dict]:
        return [
            {"type": "text", "text": STATIC_PROMPT, "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": call_context(self.retailer, self.retailer.language)},
        ]

    def _create(self):
        client = get_client()
        kwargs: dict[str, Any] = dict(
            model=self.model,
            max_tokens=16000,
            system=self._system(),
            tools=TOOLS,
            messages=self.messages,
            output_config={"effort": config.AGENT_EFFORT},
        )
        if config.USE_REFUSAL_FALLBACK and self.model.startswith(_FALLBACK_MODELS):
            # Server-side refusal fallback: a declined turn is re-run on a fallback model
            return client.beta.messages.create(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs
            )
        return client.messages.create(**kwargs)

    def _track_usage(self, resp) -> None:
        u = getattr(resp, "usage", None)
        if not u:
            return
        for k in self.usage:
            self.usage[k] += getattr(u, k, 0) or 0

    # --------------------------------------------------------------- the loop
    def _run_agent(self) -> str:
        """Run model <-> tools until the model produces its spoken reply."""
        spoken_parts: list[str] = []
        for _ in range(config.MAX_TOOL_ROUNDS_PER_TURN):
            t0 = time.time()
            try:
                resp = self._create()
            except anthropic.RateLimitError as e:
                log.warning("rate limited: %s", e)
                return self._fallback_and_escalate("LLM rate limited")
            except anthropic.APIStatusError as e:
                log.error("API error %s: %s", e.status_code, e)
                return self._fallback_and_escalate(f"LLM API error {e.status_code}")
            except anthropic.APIConnectionError as e:
                log.error("connection error: %s", e)
                return self._fallback_and_escalate("LLM connection error")
            self._track_usage(resp)
            latency = round(time.time() - t0, 2)

            if resp.stop_reason == "refusal":
                return self._fallback_and_escalate("model declined the turn")

            # Append the full content (incl. thinking blocks) unchanged - history stays append-only
            self.messages.append({"role": "assistant", "content": resp.content})
            texts = [b.text for b in resp.content if getattr(b, "type", "") == "text" and b.text.strip()]
            spoken_parts.extend(texts)
            tool_uses = [b for b in resp.content if getattr(b, "type", "") == "tool_use"]

            if not tool_uses:
                break

            results = []
            for tu in tool_uses:
                args = tu.input if isinstance(tu.input, dict) else {}
                out, is_err = self.executor.run(tu.name, args)
                self.tool_trace.append({
                    "turn": self.turn_count, "tool": tu.name, "input": args,
                    "output": json.loads(out), "is_error": is_err, "llm_latency_s": latency,
                })
                results.append({"type": "tool_result", "tool_use_id": tu.id, "content": out, "is_error": is_err})
            # All results for one assistant turn go back in a single user message
            self.messages.append({"role": "user", "content": results})
            if resp.stop_reason == "max_tokens":
                break
        else:
            log.warning("tool round limit hit on %s", self.call_id)

        reply = " ".join(spoken_parts).strip()
        if not reply:
            reply = "जी, एक सेकंड..." if self.language == "Hindi" else "Sorry, one moment please."
        return reply

    def _fallback_and_escalate(self, reason: str) -> str:
        """Fail safe: never leave the retailer hanging; hand over to a human."""
        if not self.has_event("escalation"):
            self.log_event("escalation", reason=f"Agent failure: {reason}", urgency="high")
        if self.orders.draft.status not in {"CONFIRMED", "CANCELLED"} and self.orders.draft.lines:
            self.orders.cancel(f"agent failure: {reason}")
        self.ended = True
        self.outcome = self.outcome or "escalated_to_human"
        return FALLBACK_LINE.get(self.language, FALLBACK_LINE["English"])

    # --------------------------------------------------------------- public API
    def start(self) -> dict:
        with self.lock:
            self.messages.append({"role": "user", "content": CALL_CONNECTED})
            reply = self._run_agent()
            self.transcript.append({"speaker": "agent", "text": reply, "language": self.language,
                                    "at": datetime.now().isoformat(timespec="seconds")})
            if self.ended:
                self._write_call_log()
            return self.state(reply)

    def respond(self, retailer_text: str, asr_confidence: float | None = None) -> dict:
        with self.lock:
            if self.ended:
                return self.state("")
            self.turn_count += 1
            text = (retailer_text or "").strip() or "[SILENCE]"
            self.transcript.append({"speaker": "retailer", "text": text, "asr_confidence": asr_confidence,
                                    "at": datetime.now().isoformat(timespec="seconds")})
            tagged = text
            if asr_confidence is not None and asr_confidence < config.ASR_CONFIDENCE_THRESHOLD:
                tagged = f"[ASR low confidence {asr_confidence:.2f} - transcript may be wrong] {text}"
            self.messages.append({"role": "user", "content": tagged})
            reply = self._run_agent()
            self.transcript.append({"speaker": "agent", "text": reply, "language": self.language,
                                    "at": datetime.now().isoformat(timespec="seconds")})
            if self.ended:
                self._write_call_log()
            return self.state(reply)

    def hang_up(self) -> dict:
        """Retailer / operator hung up."""
        with self.lock:
            if not self.ended:
                if self.orders.draft.status not in {"CONFIRMED", "CANCELLED"} and self.orders.draft.lines:
                    self.orders.cancel("call disconnected before confirmation")
                self.outcome = self.outcome or (
                    "order_placed" if self.orders.draft.status == "CONFIRMED" else "disconnected")
                self.ended = True
                self._write_call_log()
            return self.state("")

    def state(self, reply: str) -> dict:
        return {
            "call_id": self.call_id,
            "reply": reply,
            "language": self.language,
            "locale": self.locale,
            "ended": self.ended,
            "outcome": self.outcome,
            "identity_verified": self.identity_verified,
            "cart": self.orders.cart(),
            "order_record": self.orders.draft.order_record,
            "events": self.crm.for_call(self.call_id),
            "tool_trace": self.tool_trace[-30:],
            "transcript": self.transcript,
        }

    def _write_call_log(self) -> None:
        rec = {
            "call_id": self.call_id,
            "retailer_id": self.retailer.retailer_id,
            "retailer_name": self.retailer.name,
            "distributor_id": self.retailer.distributor_id,
            "model": self.model,
            "started_at": datetime.fromtimestamp(self.started_at).isoformat(timespec="seconds"),
            "duration_s": round(time.time() - self.started_at, 1),
            "outcome": self.outcome,
            "summary": self.summary,
            "start_language": self.retailer.language,
            "language_switches": self.language_switches,
            "identity_verified": self.identity_verified,
            "order_id": (self.orders.draft.order_record or {}).get("order_id"),
            "order_value_inr": (self.orders.draft.order_record or {}).get("total_value_inr", 0),
            "cart_final": self.orders.cart(),
            "events": self.crm.for_call(self.call_id),
            "transcript": self.transcript,
            "tool_trace": self.tool_trace,
            "token_usage": self.usage,
        }
        path = config.OUTPUT_DIR / "calls" / f"{self.call_id}.json"
        path.write_text(json.dumps(rec, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
