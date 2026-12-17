import time
from typing import Any, Awaitable, Callable, Dict
from aiogram import BaseMiddleware
from aiogram.types import Message


class BurstVelocityMiddleware(BaseMiddleware):
    """Tracks per-user message burst velocity in memory (O(1)) to handle 30k+ member groups smoothly."""

    def __init__(self, window_seconds: int = 10):
        self.window = window_seconds
        self._timestamps: Dict[int, list[float]] = {}

    async def __call__(
        self,
        handler: Callable[[Message, Dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: Dict[str, Any],
    ) -> Any:
        if isinstance(event, Message) and event.from_user:
            uid = event.from_user.id
            now = time.monotonic()
            recent = [t for t in self._timestamps.get(uid, []) if now - t <= self.window]
            recent.append(now)
            self._timestamps[uid] = recent[-20:]
            data["burst_count"] = len(recent)
        return await handler(event, data)
