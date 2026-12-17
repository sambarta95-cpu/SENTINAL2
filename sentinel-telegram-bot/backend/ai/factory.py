from functools import lru_cache
from backend.ai.base import AIProvider
from backend.ai.gemini_provider import GeminiProvider
from backend.ai.claude_provider import ClaudeProvider
from backend.config import settings


@lru_cache(maxsize=1)
def get_ai_provider() -> AIProvider:
    if settings.AI_PROVIDER.lower() == "claude":
        return ClaudeProvider()
    return GeminiProvider()
