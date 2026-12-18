import asyncio
import json
import os
import re
from typing import Any
from google import genai
from google.genai import types

PRIMARY_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
FALLBACK_MODELS = [PRIMARY_MODEL, "gemini-3.1-flash-lite"]

HINGLISH_WORDS = {
    "bhai", "kya", "hai", "nahi", "nhi", "kar", "kr", "tum", "mera", "tera",
    "aur", "acha", "achha", "haan", "hn", "yaar", "yr", "kaise", "kyu", "kyun",
    "mein", "me", "ko", "se", "bhi", "toh", "wala", "wali", "dega", "dedo",
    "mat", "mt", "abhi", "sab", "sb", "bhaijaan", "dost", "banda",
}


def detect_language_offline(text: str) -> str:
    """Fast zero-cost language classifier for exempt users, media, or API fallback."""
    t = (text or "").strip()
    if not t:
        return "Media/Emoji"
    if re.search(r"[\u0900-\u097F]", t):
        return "Hindi"
    if re.search(r"[\u0980-\u09FF]", t):
        return "Bengali"
    if re.search(r"[\u0600-\u06FF]", t):
        return "Arabic/Urdu"
    words = set(re.findall(r"[a-zA-Z]+", t.lower()))
    if not words:
        return "Emoji/Symbol"
    if words & HINGLISH_WORDS:
        return "Hinglish"
    return "English"


class SentinelAI:
    def __init__(self, api_key: str | None = None):
        key = api_key or os.getenv("GEMINI_API_KEY", "")
        self.client = genai.Client(api_key=key) if key else None

    async def analyze_message(self, text: str) -> dict[str, Any]:
        """Returns {is_hate_speech, is_toxic, severity, language, reason} with 503 retry & fallback."""
        offline_lang = detect_language_offline(text)
        if not self.client or not (text or "").strip():
            return {
                "is_hate_speech": False,
                "is_toxic": False,
                "severity": "none",
                "language": offline_lang,
                "reason": "",
            }

        prompt = (
            "You are Sentinel, a Telegram group moderation classifier. "
            "Analyze the following chat message (may contain English, Hindi, Hinglish, Bengali, Arabic, or slang). "
            "Return ONLY valid JSON with these exact keys:\n"
            '{"is_hate_speech": bool, "is_toxic": bool, "severity": "none"|"low"|"medium"|"high", '
            '"language": "English"|"Hindi"|"Hinglish"|"Bengali"|"Arabic"|"Other", "reason": "short reason"}\n\n'
            f"Message: {text[:1000]}"
        )

        # Try primary model, retry once on transient 503/429, then fall back cleanly
        seen = []
        for model_name in FALLBACK_MODELS:
            if model_name in seen:
                continue
            seen.append(model_name)
            for attempt in range(2):
                try:
                    resp = await self.client.aio.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            temperature=0.1,
                        ),
                    )
                    data = json.loads(resp.text or "{}")
                    return {
                        "is_hate_speech": bool(data.get("is_hate_speech", False)),
                        "is_toxic": bool(data.get("is_toxic", False)),
                        "severity": str(data.get("severity", "none")),
                        "language": str(data.get("language") or offline_lang),
                        "reason": str(data.get("reason", "")),
                    }
                except Exception as exc:
                    err = str(exc).upper()
                    if ("503" in err or "UNAVAILABLE" in err or "429" in err) and attempt == 0:
                        await asyncio.sleep(1.2)
                        continue
                    break

        return {
            "is_hate_speech": False,
            "is_toxic": False,
            "severity": "none",
            "language": offline_lang,
            "reason": "fallback",
        }
