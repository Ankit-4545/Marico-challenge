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

AGENT_MODEL = os.getenv("AGENT_MODEL", "claude-opus-5-5")
AGENT_EFFORT = os.getenv("AGENT_EFFORT", "low")
SIM_MODEL = os.getenv("SIM_MODEL", "claude-opus-5-5")
# Server-side refusal fallback (beta) on supported models; set false if your SDK/platform lacks it
USE_REFUSAL_FALLBACK = os.getenv("USE_REFUSAL_FALLBACK", "true").lower() in {"1", "true", "yes"}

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
