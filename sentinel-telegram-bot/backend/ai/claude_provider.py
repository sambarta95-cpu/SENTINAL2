import asyncio
import json
import logging
from typing import Any, Dict, List
from anthropic import AsyncAnthropic
from backend.ai.base import AIProvider
from backend.ai.gemini_provider import (
    MODERATION_SYSTEM_PROMPT,
    OWNER_ANALYST_PROMPT,
    BUILDER_CONVERSE_PROMPT,
    _safe_json_loads,
)
from backend.config import settings

logger = logging.getLogger(__name__)


class ClaudeProvider(AIProvider):
    """Drop-in Anthropic Claude provider. Enable anytime by setting AI_PROVIDER=claude & CLAUDE_API_KEY."""

    def __init__(self):
        self.model = settings.CLAUDE_MODEL
        self.client = AsyncAnthropic(api_key=settings.CLAUDE_API_KEY) if settings.CLAUDE_API_KEY else None
        self._semaphore = asyncio.Semaphore(settings.AI_MAX_CONCURRENCY)

    async def _generate(self, system_prompt: str, user_prompt: str, max_tokens: int = 2048) -> str:
        if not self.client:
            raise RuntimeError("CLAUDE_API_KEY is not configured.")
        async with self._semaphore:
            msg = await self.client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
            )
            return "".join(block.text for block in msg.content if hasattr(block, "text"))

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
            "reason": "Claude unavailable",
            "warning_message": "",
        }
        prompt = (
            f"Strictness: {strictness}\n"
            f"User History: warnings={user_context.get('warnings_count', 0)}, "
            f"prior_risk={user_context.get('risk_score', 0.0):.2f}\n"
            f"Message:\n{text}"
        )
        try:
            raw = await self._generate(MODERATION_SYSTEM_PROMPT, prompt, max_tokens=512)
            return _safe_json_loads(raw, fallback)
        except Exception as e:
            logger.error("Claude moderation error: %s", e)
            return fallback

    async def owner_chat(
        self,
        user_message: str,
        group_analytics_context: Dict[str, Any],
        history: List[Dict[str, str]],
    ) -> str:
        history_text = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in history[-8:])
        prompt = (
            f"LIVE GROUP TELEMETRY:\n{json.dumps(group_analytics_context, indent=2)}\n\n"
            f"RECENT CONVERSATION:\n{history_text}\n\n"
            f"OWNER MESSAGE: {user_message}"
        )
        return await self._generate(OWNER_ANALYST_PROMPT, prompt, max_tokens=1500)

    async def builder_converse(
        self,
        user_message: str,
        history: List[Dict[str, str]],
    ) -> Dict[str, Any]:
        fallback = {
            "reply": "Could you clarify the trigger or schedule you'd like?",
            "ready_to_build": False,
            "spec_summary": "",
            "plugin_blueprint": None,
        }
        history_text = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in history[-10:])
        raw = await self._generate(BUILDER_CONVERSE_PROMPT, f"{history_text}\n\nUSER: {user_message}")
        return _safe_json_loads(raw, fallback)

    async def generate_standalone_bot_code(self, spec_summary: str) -> Dict[str, str]:
        system = (
            "You are an expert Python Telegram bot engineer using aiogram v3. "
            "Respond ONLY with valid JSON mapping filenames (bot.py, requirements.txt, .env.example, README.md) to contents."
        )
        raw = await self._generate(system, f"Specification:\n{spec_summary}", max_tokens=4000)
        return _safe_json_loads(raw, {})
