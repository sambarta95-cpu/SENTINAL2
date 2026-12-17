import asyncio
import json
import logging
from typing import Any, Dict, List
from google import genai
from google.genai import types
from backend.ai.base import AIProvider
from backend.config import settings

logger = logging.getLogger(__name__)

MODERATION_SYSTEM_PROMPT = """
You are Sentinel, an elite multilingual Telegram group moderation AI fluent in English, Hindi (Devanagari), and Hinglish (Romanized Hindi).
Evaluate the incoming group message for community safety violations:
1. "abuse": Profanity, personal insults, harassment, threats, or bullying in Hindi, English, or Hinglish.
2. "hate_speech": Racism, casteism, religious slurs, gender-based abuse, or discrimination.
3. "illegal_18_plus": Promotion or sharing of illegal adult/explicit material, scams, or unlawful services.
4. "spam": Malicious links, phishing, repeated promotional spam, or raid behavior.
5. "none": Normal conversation, friendly banter, or benign messages.

Strictness levels:
- "relaxed": Only flag clear hate speech, illegal_18_plus, or severe harassment.
- "balanced": Flag clear abuse, hate speech, illegal_18_plus, and spam; ignore mild slang among friends.
- "strict": Flag all profanity, insults, hate speech, spam, and illegal_18_plus.

Respond ONLY with valid JSON matching this exact schema:
{
  "is_violation": boolean,
  "category": "none" | "abuse" | "hate_speech" | "illegal_18_plus" | "spam",
  "severity": number between 0.0 and 1.0,
  "language": "hindi" | "english" | "hinglish" | "other",
  "recommended_action": "none" | "warn" | "mute_and_escalate",
  "reason": "short objective explanation for moderators",
  "warning_message": "brief, firm warning in the same language (empty string if no violation)"
}
Use "mute_and_escalate" when severity >= 0.75 (severe hate speech, illegal_18_plus, extreme abuse, or repeat offender).
"""

OWNER_ANALYST_PROMPT = """
You are Sentinel, a highly intelligent, respectful, and loyal AI Chief of Security for a Telegram group.
You are speaking privately with the Group Owner (or an Owner-approved Admin).
- Address them with warmth and respect, matching their language (Hindi, English, or Hinglish).
- Ground your answers in the LIVE GROUP TELEMETRY JSON provided below.
- Give crisp, actionable, insightful breakdowns of community health, risky members, escalations, and trends.
- Never fabricate metrics not present in the telemetry.
"""

BUILDER_CONVERSE_PROMPT = """
You are Sentinel's AI Bot & Feature Architect.
You speak fluently in Hindi, English, and Hinglish (match the user's language).
Your job is to understand what Telegram automation or bot the user wants to create:
1. If key details are missing (e.g., schedule interval, target action, trigger keywords, message content), ask 1-2 brief, friendly clarifying questions.
2. Once you clearly understand what they want, set "ready_to_build": true and provide a concise "spec_summary" plus a "plugin_blueprint" if it can run inside Sentinel.

Supported internal plugin_blueprint types:
- {"plugin_type": "scheduled_message", "name": "...", "interval_minutes": 120, "text": "..."}
- {"plugin_type": "auto_pin_random", "name": "...", "interval_minutes": 120}
- {"plugin_type": "keyword_reply", "name": "...", "keywords": ["..."], "reply_text": "..."}

Respond ONLY with valid JSON:
{
  "reply": "your conversational reply to the user",
  "ready_to_build": boolean,
  "spec_summary": "clear technical summary of the requested feature/bot",
  "plugin_blueprint": object or null
}
"""


def _safe_json_loads(raw: str, fallback: Dict[str, Any]) -> Dict[str, Any]:
    text = (raw or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        return json.loads(text)
    except Exception:
        logger.warning("Failed to parse JSON from Gemini response: %s", text[:200])
        return fallback


class GeminiProvider(AIProvider):
    def __init__(self):
        self.api_key = settings.GEMINI_API_KEY
        self.model = settings.GEMINI_MODEL
        self.client = genai.Client(api_key=self.api_key) if self.api_key else None
        self._semaphore = asyncio.Semaphore(settings.AI_MAX_CONCURRENCY)

    async def _generate(self, system_instruction: str, prompt: str, json_mode: bool = False) -> str:
        if not self.client:
            raise RuntimeError("GEMINI_API_KEY is not configured.")

        config_kwargs: Dict[str, Any] = {
            "system_instruction": system_instruction,
            "temperature": 0.2 if json_mode else 0.6,
        }
        if json_mode:
            config_kwargs["response_mime_type"] = "application/json"

        def _call():
            resp = self.client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(**config_kwargs),
            )
            return resp.text or ""

        async with self._semaphore:
            return await asyncio.to_thread(_call)

    async def analyze_message(
        self,
        text: str,
        user_context: Dict[str, Any],
        strictness: str = "balanced",
    ) -> Dict[str, Any]:
        fallback = {
            "is_violation": False,
            "category": "none",
            "severity": 0.0,
            "language": "other",
            "recommended_action": "none",
            "reason": "AI unavailable",
            "warning_message": "",
        }
        if not self.client:
            return fallback

        prompt = (
            f"Strictness: {strictness}\n"
            f"User History: warnings={user_context.get('warnings_count', 0)}, "
            f"prior_risk={user_context.get('risk_score', 0.0):.2f}\n"
            f"Message to evaluate:\n{text}"
        )
        try:
            raw = await self._generate(MODERATION_SYSTEM_PROMPT, prompt, json_mode=True)
            return _safe_json_loads(raw, fallback)
        except Exception as e:
            logger.error("Gemini moderation error: %s", e)
            return fallback

    async def owner_chat(
        self,
        user_message: str,
        group_analytics_context: Dict[str, Any],
        history: List[Dict[str, str]],
    ) -> str:
        if not self.client:
            return "Sir/Ma'am, GEMINI_API_KEY is not configured yet. Please add it in your Railway environment variables."

        history_text = "\n".join(
            f"{m['role'].upper()}: {m['content']}" for m in history[-8:]
        )
        prompt = (
            f"LIVE GROUP TELEMETRY:\n{json.dumps(group_analytics_context, indent=2)}\n\n"
            f"RECENT CONVERSATION:\n{history_text}\n\n"
            f"OWNER MESSAGE: {user_message}"
        )
        try:
            return await self._generate(OWNER_ANALYST_PROMPT, prompt, json_mode=False)
        except Exception as e:
            logger.error("Gemini owner_chat error: %s", e)
            return f"Apologies, I encountered a temporary AI error while analyzing telemetry: {e}"

    async def builder_converse(
        self,
        user_message: str,
        history: List[Dict[str, str]],
    ) -> Dict[str, Any]:
        fallback = {
            "reply": "Could you share a bit more detail about what trigger or schedule you want for this bot feature?",
            "ready_to_build": False,
            "spec_summary": "",
            "plugin_blueprint": None,
        }
        if not self.client:
            fallback["reply"] = "GEMINI_API_KEY is not configured yet."
            return fallback

        history_text = "\n".join(
            f"{m['role'].upper()}: {m['content']}" for m in history[-10:]
        )
        prompt = f"CONVERSATION SO FAR:\n{history_text}\n\nUSER: {user_message}"
        try:
            raw = await self._generate(BUILDER_CONVERSE_PROMPT, prompt, json_mode=True)
            return _safe_json_loads(raw, fallback)
        except Exception as e:
            logger.error("Gemini builder_converse error: %s", e)
            return fallback

    async def generate_standalone_bot_code(self, spec_summary: str) -> Dict[str, str]:
        system = (
            "You are an expert Python Telegram bot engineer using aiogram v3. "
            "Generate a clean, complete, production-ready standalone Telegram bot for the specification. "
            'Respond ONLY with valid JSON mapping filenames to file contents: '
            '{"bot.py": "...", "requirements.txt": "...", ".env.example": "...", "README.md": "..."}'
        )
        raw = await self._generate(system, f"Specification:\n{spec_summary}", json_mode=True)
        files = _safe_json_loads(raw, {})
        if "bot.py" not in files:
            files["bot.py"] = (
                "import asyncio, os\n"
                "from aiogram import Bot, Dispatcher\n"
                "async def main():\n"
                "    bot = Bot(token=os.environ['BOT_TOKEN'])\n"
                "    dp = Dispatcher()\n"
                "    await dp.start_polling(bot)\n"
                "if __name__ == '__main__':\n"
                "    asyncio.run(main())\n"
            )
            files["requirements.txt"] = "aiogram>=3.15.0\npython-dotenv>=1.0.1\n"
            files[".env.example"] = "BOT_TOKEN=your_token_here\n"
            files["README.md"] = f"# Generated Bot\n\nSpecification: {spec_summary}\n"
        return files
