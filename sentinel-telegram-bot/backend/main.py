import os, sys
for _d in (os.path.dirname(os.path.abspath(__file__)), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))):
    if _d not in sys.path:
        sys.path.insert(0, _d)
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from aiogram import Bot
from aiogram.enums import ChatType
from aiogram.types import Message

from backend.api.routes import router as api_router
from backend.bot.setup import create_dispatcher
from backend.config import settings
from backend.db.database import init_db
from backend.services.plugin_engine import PluginEngine

from sentinel_db import SentinelDB
from sentinel_gemini import SentinelAI, detect_language_offline
from sentinel_handlers import SentinelFeatureHandlers
from sentinel_miniapp_api import create_fastapi_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
logger = logging.getLogger("sentinel")

# Normalize SQLAlchemy-style URLs so asyncpg connects cleanly
_raw_db_url = getattr(settings, "DATABASE_URL", "") or os.getenv("DATABASE_URL", "")
if _raw_db_url.startswith("postgresql+asyncpg://"):
    _raw_db_url = _raw_db_url.replace("postgresql+asyncpg://", "postgresql://", 1)

sentinel_db = SentinelDB(_raw_db_url)
sentinel_ai = SentinelAI(getattr(settings, "GEMINI_API_KEY", None) or os.getenv("GEMINI_API_KEY"))
sentinel_features = SentinelFeatureHandlers(sentinel_db, sentinel_ai)


async def sentinel_message_middleware(handler, event: Message, data: dict):
    """Counts member text/photos/stickers/GIFs, excludes bots & /ignore, and exempts /approve users."""
    if event.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
        if not event.sender_chat and event.from_user and not event.from_user.is_bot:
            chat_id = event.chat.id
            user = event.from_user
            if not await sentinel_db.is_ignored(chat_id, user.id):
                text = (event.text or event.caption or "").strip()
                msg_type = sentinel_features._classify_msg_type(event)
                lang = detect_language_offline(text) if text else msg_type.capitalize()
                try:
                    await sentinel_db.record_live_message(
                        chat_id=chat_id,
                        user_id=user.id,
                        display_name=user.full_name,
                        username=user.username or "",
                        tg_message_id=event.message_id,
                        msg_type=msg_type,
                        language=lang,
                    )
                except Exception as exc:
                    logger.warning("Sentinel stat log skipped: %s", exc)

                is_cmd = text.startswith("/") or text.lower() in {"rep list", "replist"}
                if not is_cmd and await sentinel_db.is_approved(chat_id, user.id):
                    return None  # Exempt /approve members from moderation checks

    return await handler(event, data)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await sentinel_db.connect()
    logger.info("Database initialized (including Sentinel stats & whitelist tables).")

    bot_task = None
    bot = None
    plugin_engine = None

    if settings.BOT_TOKEN:
        bot = Bot(token=settings.BOT_TOKEN)
        dp = create_dispatcher()

        # Register Sentinel commands first so /lb, /rank, /rep, /approve always trigger cleanly
        dp.include_router(sentinel_features.router)
        dp.sub_routers.insert(0, dp.sub_routers.pop())
        dp.message.outer_middleware.register(sentinel_message_middleware)

        plugin_engine = PluginEngine(bot)
        setattr(bot, "plugin_engine", plugin_engine)
        plugin_engine.start()
        await plugin_engine.load_all_plugins()

        async def _run_polling():
            logger.info("Starting Sentinel Telegram Bot polling...")
            await dp.start_polling(bot, handle_signals=False)

        bot_task = asyncio.create_task(_run_polling())
    else:
        logger.warning("BOT_TOKEN not set — running FastAPI dashboard server only.")

    yield

    if plugin_engine:
        plugin_engine.stop()
    if bot_task:
        bot_task.cancel()
    if bot:
        await bot.session.close()
    await sentinel_db.close()


app = FastAPI(title="Sentinel AI Telegram Super Bot", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)
app.include_router(create_fastapi_router(sentinel_db))

ROOT_DIR = os.path.dirname(os.path.dirname(__file__))
DIST_DIR = os.path.join(ROOT_DIR, "miniapp", "dist")


@app.get("/sentinel-panel")
async def serve_sentinel_panel():
    panel_path = os.path.join(os.path.dirname(__file__), "miniapp_panel.html")
    if os.path.isfile(panel_path):
        return FileResponse(panel_path)
    return JSONResponse({"error": "Upload miniapp_panel.html to the repo root first."}, status_code=404)


if os.path.isdir(DIST_DIR):
    assets_dir = os.path.join(DIST_DIR, "assets")
    if os.path.isdir(assets_dir):
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}")
    async def serve_miniapp(full_path: str):
        return FileResponse(os.path.join(DIST_DIR, "index.html"))
