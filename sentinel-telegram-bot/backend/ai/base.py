from abc import ABC, abstractmethod
from typing import Any, Dict, List


class AIProvider(ABC):
    """Pluggable AI interface so Sentinel runs on Google Gemini now and swaps to Claude seamlessly."""

    @abstractmethod
    async def analyze_message(
        self,
        text: str,
        user_context: Dict[str, Any],
        strictness: str = "balanced",
    ) -> Dict[str, Any]:
        pass

    @abstractmethod
    async def owner_chat(
        self,
        user_message: str,
        group_analytics_context: Dict[str, Any],
        history: List[Dict[str, str]],
    ) -> str:
        pass

    @abstractmethod
    async def builder_converse(
        self,
        user_message: str,
        history: List[Dict[str, str]],
    ) -> Dict[str, Any]:
        pass

    @abstractmethod
    async def generate_standalone_bot_code(self, spec_summary: str) -> Dict[str, str]:
        pass
