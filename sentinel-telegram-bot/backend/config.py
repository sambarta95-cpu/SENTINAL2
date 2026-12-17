from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Optional


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    BOT_TOKEN: str = ""
    OWNER_ID: int = 0
    DEFAULT_GROUP_ID: Optional[int] = None

    AI_PROVIDER: str = "gemini"  # "gemini" or "claude"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-3.8-flash"

    CLAUDE_API_KEY: str = ""
    CLAUDE_MODEL: str = "claude-sonnet-4-5-20250929"

    DATABASE_URL: str = ""
    WEBAPP_URL: str = "http://localhost:8000"
    PORT: int = 8000

    AI_MAX_CONCURRENCY: int = 10
    CRITICAL_MUTE_THRESHOLD: float = 0.75

    @property
    def async_database_url(self) -> str:
        if not self.DATABASE_URL:
            return "sqlite+aiosqlite:///./sentinel_local.db"
        url = self.DATABASE_URL.strip()
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+asyncpg://", 1)
        if url.startswith("postgresql://") and "+asyncpg" not in url:
            return url.replace("postgresql://", "postgresql+asyncpg://", 1)
        return url


settings = Settings()
