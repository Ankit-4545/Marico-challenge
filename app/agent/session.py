"""A single outbound call: state + the Google Gemini tool-calling loop.

Uses Gemini through its OpenAI-compatible Chat Completions endpoint (so the
`openai` SDK is the client) with function calling and a manual tool
loop (we host the loop so that order state, guardrails and logging stay in our
process and latency stays predictable for voice).
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Callable, Optional

import openai

from .. import config
from ..catalog import Catalog
from ..crm import CRM
from ..data_store import DataStore, Retailer
from ..order_manager import OrderManager
from ..recommender import Recommender
from .prompts import STATIC_PROMPT, call_context
from .tools import OPENAI_TOOLS, ToolExecutor

log = logging.getLogger("marico.agent")

_client: Optional[openai.OpenAI] = None


def get_client() -> openai.OpenAI:
    """OpenAI SDK client pointed at Gemini's OpenAI-compatible endpoint."""
    global _client
    if _client is None:
        if not config.GEMINI_API_KEY:
            raise RuntimeError("GEMINI_API_KEY is not set (put it in .env or export it)")
        # Short timeout for voice.
        _client = openai.OpenAI(api_key=config.GEMINI_API_KEY, base_url=config.GEMINI_BASE_URL,
                                timeout=config.LLM_TIMEOUT_S, max_retries=config.LLM_MAX_RETRIES)
    return _client


def _tool_call_dict(tc) -> dict:
    """Assistant tool call for the history, keeping Gemini's thought signature.

    Gemini 3 models return `extra_content.google.thought_signature` on tool calls and
    reject the next request (400) if it is not sent back unchanged.
    """
    d: dict[str, Any] = {"id": tc.id, "type": "function",
                         "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"}}
    extra = getattr(tc, "extra_content", None) or (getattr(tc, "model_extra", None) or {}).get("extra_content")
    if extra:
        d["extra_content"] = extra
    return d


CALL_CONNECTED ="[CALL CONNECTED - the retailer has picked up the phone and said 'Hello?'. Open the call.]"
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
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "cached_prompt_tokens": 0}
        self.lock = threading.Lock()
        self.executor = ToolExecutor(self)
        # Optional live progress hook (CLI --trace): on_event(kind, info_dict)
        self.on_event: Optional[Callable[[str, dict], None]] = None

    # --------------------------------------------------------------- helpers
    @property
    def locale(self) -> str:
        return config.LANGUAGE_LOCALES.get(self.language, "hi-IN")

    def log_event(self, event_type: str, **payload) -> dict:
        return self.crm.log(event_type, self.retailer.retailer_id, self.call_id, **payload)

    def has_event(self, event_type: str) -> bool:
        return any(e["event_type"] == event_type for e in self.crm.for_call(self.call_id))

    def _system(self) -> list[dict]:
        # One system message (Gemini takes a single system instruction). The static prompt comes
        # first so Gemini's implicit prefix caching can reuse it across calls.
        return [{"role": "system",
                 "content": STATIC_PROMPT + "\n\n" + call_context(self.retailer, self.retailer.language)}]

    def _create(self):
        kwargs: dict[str, Any] = dict(
            model=self.model,
            messages=self._system() + self.messages,
            tools=OPENAI_TOOLS,
            tool_choice="auto",
            max_tokens=4000,
        )
        if config.AGENT_REASONING_EFFORT:
            kwargs["reasoning_effort"] = config.AGENT_REASONING_EFFORT
        return get_client().chat.completions.create(**kwargs)

    def _track_usage(self, resp) -> None:
        u = getattr(resp, "usage", None)
        if not u:
            return
        self.usage["prompt_tokens"] += u.prompt_tokens or 0
        self.usage["completion_tokens"] += u.completion_tokens or 0
        details = getattr(u, "prompt_tokens_details", None)
        self.usage["cached_prompt_tokens"] += (getattr(details, "cached_tokens", 0) or 0) if details else 0

    # --------------------------------------------------------------- the loop
    def _run_agent(self) -> str:
        """Run model <-> tools until the model produces its spoken reply."""
        spoken_parts: list[str] = []
        for _ in range(config.MAX_TOOL_ROUNDS_PER_TURN):
            t0 = time.time()
            self._emit("llm_request", model=self.model)
            try:
                resp = self._create()
            except openai.RateLimitError as e:
                log.warning("rate limited: %s", e)
                return self._fallback_and_escalate("LLM rate limited")
            except openai.APIStatusError as e:
                # Include the response body: Gemini explains 404s there (e.g. unknown/retired model)
                log.error("API error %s (model=%s): %s", e.status_code, self.model,
                          getattr(e, "body", None) or getattr(e.response, "text", "") or e)
                return self._fallback_and_escalate(f"LLM API error {e.status_code}")
            except openai.APIConnectionError as e:
                log.error("connection error: %s", e)
                return self._fallback_and_escalate("LLM connection error")
            self._track_usage(resp)
            latency = round(time.time() - t0, 2)

            choice = resp.choices[0]
            msg = choice.message
            if getattr(msg, "refusal", None) or choice.finish_reason == "content_filter":
                return self._fallback_and_escalate("model declined the turn")

            tool_calls = [tc for tc in (msg.tool_calls or []) if getattr(tc, "type", "function") == "function"]
            self._emit("llm_response", latency_s=latency, finish_reason=choice.finish_reason,
                       tool_calls=len(tool_calls))

            # Append the assistant message (text + tool calls) - history stays append-only
            # (content None rather than "" alongside tool calls: Gemini rejects empty text parts)
            assistant_msg: dict[str, Any] = {"role": "assistant",
                                             "content": msg.content or (None if tool_calls else "")}
            if tool_calls:
                assistant_msg["tool_calls"] = [_tool_call_dict(tc) for tc in tool_calls]
            self.messages.append(assistant_msg)
            if msg.content and msg.content.strip():
                spoken_parts.append(msg.content.strip())

            if not tool_calls:
                break

            # Every tool call must get its own "tool" message answering its id
            for tc in tool_calls:
                name = tc.function.name
                try:
                    args = json.loads(tc.function.arguments or "{}")
                    if not isinstance(args, dict):
                        args = {}
                    out, is_err = self.executor.run(name, args)
                except json.JSONDecodeError:
                    args = {}
                    out, is_err = json.dumps({"error": "invalid_arguments",
                                              "message": "Tool arguments were not valid JSON; call again."}), True
                self.tool_trace.append({
                    "turn": self.turn_count, "tool": name, "input": args,
                    "output": json.loads(out), "is_error": is_err, "llm_latency_s": latency,
                })
                self.messages.append({"role": "tool", "tool_call_id": tc.id, "content": out})
                self._emit("tool", tool=name, input=args, is_error=is_err)
            if choice.finish_reason == "length":
                break
        else:
            log.warning("tool round limit hit on %s", self.call_id)

        reply = " ".join(spoken_parts).strip()
        if not reply:
            reply = "जी, एक सेकंड..." if self.language == "Hindi" else "Sorry, one moment please."
        return reply

    def _emit(self, kind: str, **info) -> None:
        if self.on_event:
            try:
                self.on_event(kind, info)
            except Exception:  # noqa: BLE001 - tracing must never break a call
                log.exception("on_event hook failed")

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
