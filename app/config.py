"""Central configuration (read from environment / .env)."""
from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv is optional
    pass

BASE_DIR = Path(__file__).resolve().parent.parent

DATA_PATH = Path(os.getenv("DATA_PATH", BASE_DIR / "Marico_Synthetic_Data.xlsx"))
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", BASE_DIR / "outputs"))

# Google Gemini models, called through Gemini's OpenAI-compatible endpoint.
# Credentials come from GEMINI_API_KEY (or GOOGLE_API_KEY).
GEMINI_API_KEY = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
GEMINI_BASE_URL = os.getenv(
    "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"
).strip()
AGENT_MODEL = os.getenv("AGENT_MODEL", "gemini-3.5-flash")
SIM_MODEL = os.getenv("SIM_MODEL", "gemini-3.5-flash-lite")
# Gemini thinking budget: low|medium|high. Empty = the model's default.
AGENT_REASONING_EFFORT = os.getenv("AGENT_REASONING_EFFORT", "").strip().lower()
# Per-request timeout and retries for the LLM API (keep short for voice)
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "30"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "1"))

REPLY_SCRIPT = os.getenv("REPLY_SCRIPT", "native").lower()  # native | roman
ALLOW_DNC_OVERRIDE = os.getenv("ALLOW_DNC_OVERRIDE", "false").lower() in {"1", "true", "yes"}

# Speech-recognition confidence below which the agent must ask for repetition (CS18)
ASR_CONFIDENCE_THRESHOLD = float(os.getenv("ASR_CONFIDENCE_THRESHOLD", "0.55"))

# Safety caps on the agent loop
MAX_TOOL_ROUNDS_PER_TURN = int(os.getenv("MAX_TOOL_ROUNDS_PER_TURN", "8"))
MAX_UNITS_PER_LINE = int(os.getenv("MAX_UNITS_PER_LINE", "500"))

# Language name -> BCP-47 locale used by browser speech recognition / synthesis
LANGUAGE_LOCALES = {
    "Hindi": "hi-IN",
    "English": "en-IN",
    "Tamil": "ta-IN",
    "Gujarati": "gu-IN",
    "Marathi": "mr-IN",
    "Telugu": "te-IN",
    "Kannada": "kn-IN",
    "Malayalam": "ml-IN",
    "Bengali": "bn-IN",
    "Odia": "or-IN",
    "Assamese": "as-IN",
    "Punjabi": "pa-IN",
}

for sub in ("orders", "calls"):
    (OUTPUT_DIR / sub).mkdir(parents=True, exist_ok=True)
