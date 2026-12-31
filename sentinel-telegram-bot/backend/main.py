import os
import sys

for _d in (os.path.dirname(os.path.abspath(__file__)), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))):
    if _d not in sys.path:
        sys.path.insert(0, _d)

import asyncio
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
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
from sentinel_disable import SentinelDisableManager
from sentinel_features import (
    FeaturesStore,
    _make_log_forwarder,
    create_features_api_router,
    create_features_router,
)
from sentinel_gemini import SentinelAI, detect_language_offline
from sentinel_handlers import SentinelFeatureHandlers
from sentinel_miniapp_api import create_miniapp_router
from sentinel_rose import SentinelRoseHandlers
from sentinel_tags import sync_auto_tag
from sentinel_ui import (
    SentinelUIMiddleware,
    create_mod_actions_router,
    load_custom_emojis,
    register_log_forwarder,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
logger = logging.getLogger("sentinel")

_raw_db_url = getattr(settings, "DATABASE_URL", "") or os.getenv("DATABASE_URL", "")
if _raw_db_url.startswith("postgresql+asyncpg://"):
    _raw_db_url = _raw_db_url.replace("postgresql+asyncpg://", "postgresql://", 1)

sentinel_db = SentinelDB(_raw_db_url)
sentinel_ai = SentinelAI(getattr(settings, "GEMINI_API_KEY", None) or os.getenv("GEMINI_API_KEY"))
sentinel_features = SentinelFeatureHandlers(sentinel_db, sentinel_ai)
sentinel_rose = SentinelRoseHandlers(sentinel_db)
disable_mgr = SentinelDisableManager(sentinel_db)

_features_db_path = os.getenv(
    "SENTINEL_FEATURES_DB",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "sentinel_features.db"),
)
features_store = FeaturesStore(_features_db_path)
_seen_chats: set[int] = set()
_features_router_ref = None

bot = Bot(token=settings.BOT_TOKEN) if settings.BOT_TOKEN else None


async def sentinel_message_middleware(handler, event: Message, data: dict):
    """
    1. Logs member stats (skips bots & /ignore) and syncs Framed / Sleek auto-tags.
    2. Runs Rose federation-ban enforcement, word blacklist, and custom /filter auto-replies.
    3. Keeps abusive-language AI moderation OFF by default until toggled on via /aimod on.
    """
    active_bot: Bot = data["bot"]

    if event.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
        if event.chat.id not in _seen_chats:
            _seen_chats.add(event.chat.id)
            try:
                features_store.upsert_chat(
                    event.chat.id,
                    event.chat.title or f"Group {event.chat.id}",
                    str(event.chat.type.value if hasattr(event.chat.type, "value") else event.chat.type),
                    bool(getattr(event.chat, "is_forum", False)),
                )
            except Exception:
                pass

        if not event.sender_chat and event.from_user and not event.from_user.is_bot:
            chat_id = event.chat.id
            user = event.from_user

            # Run Rose checks (fban, word blacklist, custom /filter replies)
            moderated = await sentinel_rose.check_incoming_message(event, active_bot)
            if moderated:
                return None

            # Record live message stats + background Framed / Sleek auto-tag sync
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
                    asyncio.create_task(sync_auto_tag(active_bot, sentinel_db, chat_id, user.id))
                except Exception as exc:
                    logger.warning("Sentinel stat log skipped: %s", exc)

                in_changes_session = bool(
                    _features_router_ref
                    and getattr(_features_router_ref, "has_session", None)
                    and _features_router_ref.has_session(chat_id, user.id)
                )
                is_cmd = text.startswith("/") or text.lower() in {"rep list", "replist"}
                if is_cmd or in_changes_session:
                    return await handler(event, data)

                # Skip legacy abusive-language AI moderation if user is /approve OR if AI mod is OFF (default)
                if await sentinel_db.is_approved(chat_id, user.id):
                    return None
                chat_cfg = await sentinel_db.get_chat_settings(chat_id)
                if not chat_cfg.get("ai_mod_enabled", False):
                    return None

    return await handler(event, data)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _features_router_ref

    await init_db()
    await sentinel_db.connect()
    logger.info("Database initialized (Sentinel stats, cards, tags & Rose admin suite ready).")

    bot_task = None
    plugin_engine = None

    if bot:
        # Load Two-Tier emoji packs, global UI/button middleware, and Secondary Log forwarder
        bot.session.middleware(SentinelUIMiddleware())
        await load_custom_emojis(bot)
        register_log_forwarder(_make_log_forwarder(features_store))

        dp = create_dispatcher()
        dp.include_router(create_mod_actions_router(sentinel_db))

        # Register /disable, DM Greeter + /changes, Sentinel, and Rose routers ahead of legacy handlers
        dp.include_router(sentinel_rose.router)
        dp.sub_routers.insert(0, dp.sub_routers.pop())
        dp.include_router(sentinel_features.router)
        dp.sub_routers.insert(0, dp.sub_routers.pop())

        _features_router_ref = create_features_router(features_store)
        dp.include_router(_features_router_ref)
        dp.sub_routers.insert(0, dp.sub_routers.pop())

        dp.include_router(disable_mgr.router)
        dp.sub_routers.insert(0, dp.sub_routers.pop())

        # Outer middlewares: /disable enforcement + live message/moderation pipeline
        dp.message.outer_middleware.register(disable_mgr.middleware())
        dp.message.outer_middleware.register(sentinel_message_middleware)

        plugin_engine = PluginEngine(bot)
        setattr(bot, "plugin_engine", plugin_engine)
        plugin_engine.start()
        await plugin_engine.load_all_plugins()

        async def _run_polling():
            logger.info("Starting Sentinel Telegram Bot polling...")
            await dp.start_polling(
                bot,
                handle_signals=False,
                allowed_updates=dp.resolve_used_update_types(),
            )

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
if bot:
    app.include_router(create_miniapp_router(db=sentinel_db, bot=bot, disable_mgr=disable_mgr))
    app.include_router(create_features_api_router(features_store, bot))

ROOT_DIR = os.path.dirname(os.path.dirname(__file__))
DIST_DIR = os.path.join(ROOT_DIR, "miniapp", "dist")
NO_CACHE_HEADERS = {"Cache-Control": "no-store, no-cache, must-revalidate"}


@app.get("/sentinel-panel")
async def serve_sentinel_panel():
    for p in (
        os.path.join(os.path.dirname(__file__), "miniapp_panel.html"),
        os.path.join(ROOT_DIR, "miniapp", "miniapp_panel.html"),
        os.path.join(ROOT_DIR, "miniapp_panel.html"),
    ):
        if os.path.isfile(p):
            return FileResponse(p, headers=NO_CACHE_HEADERS)
    return HTMLResponse("<h3>Use the Import tab inside your Telegram Mini App Studio screen.</h3>")


if os.path.isdir(DIST_DIR):
    assets_dir = os.path.join(DIST_DIR, "assets")
    if os.path.isdir(assets_dir):
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")


@app.get("/{full_path:path}")
async def serve_miniapp(full_path: str):
    for p in (
        os.path.join(ROOT_DIR, "miniapp", "index.html"),
        os.path.join(ROOT_DIR, "frontend", "index.html"),
        os.path.join(DIST_DIR, "index.html"),
    ):
        if os.path.isfile(p):
            return FileResponse(p, headers=NO_CACHE_HEADERS)
    return HTMLResponse("<h3>Sentinel Mini App index.html not found.</h3>", status_code=404)
