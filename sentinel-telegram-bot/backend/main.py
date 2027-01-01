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
from aiogram.types import ChatMemberUpdated, Message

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
    send_member_join_dm_if_enabled,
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
    register_changes_provider,
    register_log_forwarder,
    reset_command_context,
    resolve_command_alias,
    set_command_context,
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
features_store = FeaturesStore(sentinel_db)

_seen_chats: set[int] = set()
_features_router_ref = None

bot = Bot(token=settings.BOT_TOKEN) if settings.BOT_TOKEN else None

# Admin panel commands that must never be overridden by join/leave templates
_SKIP_CMD_CTX = {"changes", "change", "welcome", "goodbye", "setwelcome", "setgoodbye"}


def _build_ctx(cmd: str, target_user, chat_title: str, admin_name: str = "Admin") -> dict:
    return {
        "cmd": resolve_command_alias(cmd),
        "user_id": getattr(target_user, "id", 0) if target_user else 0,
        "first_name": getattr(target_user, "first_name", "Member") if target_user else "Member",
        "full_name": getattr(target_user, "full_name", "Member") if target_user else "Member",
        "username": getattr(target_user, "username", None) if target_user else None,
        "chat_title": chat_title or "this group",
        "admin_name": admin_name or "Admin",
    }


async def sentinel_chat_member_middleware(handler, event: ChatMemberUpdated, data: dict):
    """Attach welcome/goodbye context and trigger DM Greeter without blocking sentinel_rose."""
    tok = None
    active_bot: Bot = data["bot"]
    if event.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
        old_st = getattr(event.old_chat_member.status, "value", str(event.old_chat_member.status)).lower()
        new_st = getattr(event.new_chat_member.status, "value", str(event.new_chat_member.status)).lower()
        target = event.new_chat_member.user
        if old_st in {"left", "kicked"} and new_st == "member":
            if target and not target.is_bot:
                asyncio.create_task(
                    send_member_join_dm_if_enabled(
                        active_bot, features_store, event.chat.id, event.chat.title or "this group", target
                    )
                )
            tok = set_command_context(_build_ctx("welcome", target, event.chat.title or ""))
        elif old_st in {"member", "restricted"} and new_st == "left":
            tok = set_command_context(_build_ctx("goodbye", target, event.chat.title or ""))
    try:
        return await handler(event, data)
    finally:
        if tok is not None:
            reset_command_context(tok)


async def sentinel_message_middleware(handler, event: Message, data: dict):
    """
    1. Attaches live /changes context for commands (with alias grouping) and join/leave notices.
    2. Logs member stats (skips bots & /ignore) and syncs Framed / Sleek auto-tags.
    3. Runs Rose federation-ban enforcement, word blacklist, and custom /filter auto-replies.
    """
    active_bot: Bot = data["bot"]

    if event.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
        chat_id = event.chat.id
        chat_title = event.chat.title or f"Group {chat_id}"

        if chat_id not in _seen_chats:
            _seen_chats.add(chat_id)
            try:
                await features_store.upsert_chat(
                    chat_id,
                    chat_title,
                    event.chat.username or "",
                    bool(getattr(event.chat, "is_forum", False)),
                )
            except Exception:
                pass

        # Service-message Welcome / Goodbye context
        if event.new_chat_members:
            target = next((u for u in event.new_chat_members if not u.is_bot), event.new_chat_members[0])
            tok = set_command_context(_build_ctx("welcome", target, chat_title))
            try:
                return await handler(event, data)
            finally:
                reset_command_context(tok)

        if event.left_chat_member:
            tok = set_command_context(_build_ctx("goodbye", event.left_chat_member, chat_title))
            try:
                return await handler(event, data)
            finally:
                reset_command_context(tok)

        text = (event.text or event.caption or "").strip()
        cmd_tok = None
        if text.startswith("/"):
            raw_cmd = text.split()[0].lstrip("/").split("@")[0].lower()
            if raw_cmd not in _SKIP_CMD_CTX:
                replied_user = (
                    event.reply_to_message.from_user
                    if event.reply_to_message and event.reply_to_message.from_user
                    else None
                )
                target_user = replied_user or event.from_user
                actor_name = (
                    event.from_user.full_name
                    if event.from_user
                    else (event.sender_chat.title if event.sender_chat else "Admin")
                )
                cmd_tok = set_command_context(_build_ctx(raw_cmd, target_user, chat_title, actor_name))

        try:
            if not event.sender_chat and event.from_user and not event.from_user.is_bot:
                user = event.from_user

                moderated = await sentinel_rose.check_incoming_message(event, active_bot)
                if moderated:
                    return None

                if not await sentinel_db.is_ignored(chat_id, user.id):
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

                if await sentinel_db.is_approved(chat_id, user.id):
                    return None
                chat_cfg = await sentinel_db.get_chat_settings(chat_id)
                if not chat_cfg.get("ai_mod_enabled", False):
                    return None

            return await handler(event, data)
        finally:
            if cmd_tok is not None:
                reset_command_context(cmd_tok)

    return await handler(event, data)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _features_router_ref

    await init_db()
    await sentinel_db.connect()
    await features_store.init()
    logger.info("Database initialized (PostgreSQL stats, cards, tags, Rose suite & Studio features ready).")

    bot_task = None
    plugin_engine = None

    if bot:
        bot.session.middleware(SentinelUIMiddleware())
        await load_custom_emojis(bot)
        register_log_forwarder(_make_log_forwarder(features_store))
        register_changes_provider(features_store.get_change)

        dp = create_dispatcher()

        # Priority order (inserted at front in reverse order):
        # 1. disable_mgr -> 2. mod_actions (suimod/legacy smod) -> 3. studio_features -> 4. sentinel_handlers -> 5. sentinel_rose
        dp.include_router(sentinel_rose.router)
        dp.sub_routers.insert(0, dp.sub_routers.pop())

        dp.include_router(sentinel_features.router)
        dp.sub_routers.insert(0, dp.sub_routers.pop())

        _features_router_ref = create_features_router(features_store, sentinel_db)
        dp.include_router(_features_router_ref)
        dp.sub_routers.insert(0, dp.sub_routers.pop())

        dp.include_router(create_mod_actions_router(sentinel_db))
        dp.sub_routers.insert(0, dp.sub_routers.pop())

        dp.include_router(disable_mgr.router)
        dp.sub_routers.insert(0, dp.sub_routers.pop())

        dp.message.outer_middleware.register(disable_mgr.middleware())
        dp.message.outer_middleware.register(sentinel_message_middleware)
        dp.chat_member.outer_middleware.register(sentinel_chat_member_middleware)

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
    app.include_router(create_features_api_router(features_store, bot, sentinel_db))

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
