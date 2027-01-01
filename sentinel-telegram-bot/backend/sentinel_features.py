import hashlib
import hmac
import html
import json
import logging
import os
import re
import time
from typing import Any, Optional
from urllib.parse import parse_qsl

from aiogram import Bot, F, Router
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    ChatJoinRequest,
    ChatMemberUpdated,
    InlineKeyboardMarkup,
    Message,
    User,
)
from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from sentinel_ui import (
    build_custom_keyboard,
    ce,
    clear_chat_command,
    emojify_html,
    enter_log_forward,
    exit_log_forward,
    is_in_log_forward,
    register_changes_provider,
    register_log_forwarder,
    reset_command_context,
    resolve_command_alias,
    set_command_context,
    styled_button,
)

log = logging.getLogger("sentinel.features")

DEFAULT_DM_TEXT = (
    "👋 <b>Welcome to {chat}, {first_name}!</b>\n\n"
    "Tap the buttons below to check our rules and community links."
)

DEFAULT_CHANGES_COMMANDS = [
    ("welcome", "Group Welcome Message"),
    ("goodbye", "Group Goodbye Message"),
    ("rules", "Group Rules"),
    ("info", "Info (/info, /id, /whois)"),
    ("help", "Help & Commands"),
    ("warn", "Warn (/warn, /dwarn, /swarn)"),
    ("mute", "Mute (/mute, /dmute, /tmute, /smute)"),
    ("ban", "Ban (/ban, /dban, /tban, /sban)"),
    ("kick", "Kick (/kick, /dkick, /skick)"),
]

# Built-in commands that already have their own handler in sentinel_rose / sentinel_handlers / disable_mgr
BUILTIN_HANDLED_CMDS = {
    "ban", "unban", "mute", "unmute", "warn", "resetwarns", "kick", "kickme",
    "fban", "unfban", "fbanlist", "info", "id", "whois", "infoemoji",
    "welcome", "setwelcome", "cleanwelcome", "goodbye", "setgoodbye", "cleanservice",
    "change", "changes", "disable", "enable", "disabled", "disableable",
    "rank", "card", "setbio", "lb", "daily", "weekly", "monthly", "rep", "replist",
    "quote", "q", "approve", "unapprove", "ignore", "unignore", "setstats",
    "lock", "unlock", "locks", "report", "reports", "pin", "unpin", "unpinall",
    "promote", "demote", "adminlist", "admins", "staff", "settag",
    "react", "reacts", "unreact", "rmreact", "filter", "stop", "filters",
    "addblock", "rmblock", "blacklist", "blacklistmode", "del", "purge", "spurge",
    "grantadmin", "revokeadmin", "approvedadmins", "aimod", "start",
}

VALID_STYLES = {"default", "primary", "success", "danger"}
VALID_BTN_TYPES = {"url", "popup", "message"}


def _parse_id_set(env_name: str) -> set[int]:
    raw = os.getenv(env_name, "")
    return {int(x.strip()) for x in raw.split(",") if x.strip().lstrip("-").isdigit()}


# =========================================================
# PERSISTENT POSTGRESQL STORE + SYNC WRITE-THROUGH CACHE
# =========================================================
class FeaturesStore:
    def __init__(self, sentinel_db: Any):
        self.db = sentinel_db
        self._dm_cache: dict[int, dict[str, Any]] = {}
        self._log_cache: dict[int, dict[str, Any]] = {}
        self._changes_cache: dict[int, dict[str, dict[str, Any]]] = {}
        self._chats_cache: dict[int, dict[str, Any]] = {}

    async def init(self) -> None:
        pool = getattr(self.db, "pool", None)
        if not pool:
            log.warning("FeaturesStore initialized without PostgreSQL pool — using memory cache only.")
            return

        async with pool.acquire() as conn:
            await conn.execute(
                """
                ALTER TABLE sentinel_known_chats
                    ADD COLUMN IF NOT EXISTS is_forum BOOLEAN NOT NULL DEFAULT FALSE;

                CREATE TABLE IF NOT EXISTS sentinel_dm_greeter (
                    chat_id BIGINT PRIMARY KEY,
                    enabled_join_request BOOLEAN NOT NULL DEFAULT FALSE,
                    enabled_join BOOLEAN NOT NULL DEFAULT FALSE,
                    auto_approve BOOLEAN NOT NULL DEFAULT FALSE,
                    message_html TEXT NOT NULL DEFAULT '',
                    buttons_json TEXT NOT NULL DEFAULT '[]',
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS sentinel_log_links (
                    chat_id BIGINT PRIMARY KEY,
                    enabled BOOLEAN NOT NULL DEFAULT FALSE,
                    log_chat_id BIGINT DEFAULT NULL,
                    log_chat_title TEXT NOT NULL DEFAULT '',
                    topic_id BIGINT DEFAULT NULL,
                    filters_json TEXT NOT NULL DEFAULT '{"moderation":true,"commands":true,"joins":true,"settings":true}',
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS sentinel_changes_cfg (
                    chat_id BIGINT NOT NULL,
                    cmd_name TEXT NOT NULL,
                    message_html TEXT NOT NULL DEFAULT '',
                    buttons_json TEXT NOT NULL DEFAULT '[]',
                    enabled BOOLEAN NOT NULL DEFAULT TRUE,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (chat_id, cmd_name)
                );
                """
            )
            await self._warm_cache(conn)

        log.info(
            "FeaturesStore synced from PostgreSQL (%d chats, %d DM configs, %d log links, %d custom cmds).",
            len(self._chats_cache),
            len(self._dm_cache),
            len(self._log_cache),
            sum(len(v) for v in self._changes_cache.values()),
        )

    async def _warm_cache(self, conn: Any) -> None:
        self._dm_cache.clear()
        self._log_cache.clear()
        self._changes_cache.clear()
        self._chats_cache.clear()

        for r in await conn.fetch("SELECT chat_id, title, is_forum FROM sentinel_known_chats ORDER BY updated_at DESC"):
            cid = int(r["chat_id"])
            if cid < 0:
                self._chats_cache[cid] = {
                    "chat_id": cid,
                    "title": r["title"] or f"Group {cid}",
                    "chat_type": "supergroup",
                    "is_forum": bool(r["is_forum"]),
                }

        for r in await conn.fetch("SELECT * FROM sentinel_dm_greeter"):
            try:
                btns = json.loads(r["buttons_json"] or "[]")
            except Exception:
                btns = []
            self._dm_cache[int(r["chat_id"])] = {
                "enabled_join_request": bool(r["enabled_join_request"]),
                "enabled_join": bool(r["enabled_join"]),
                "auto_approve": bool(r["auto_approve"]),
                "message_html": r["message_html"] or DEFAULT_DM_TEXT,
                "buttons": btns,
            }

        default_filters = {"moderation": True, "commands": True, "joins": True, "settings": True}
        for r in await conn.fetch("SELECT * FROM sentinel_log_links"):
            try:
                flt = {**default_filters, **json.loads(r["filters_json"] or "{}")}
            except Exception:
                flt = dict(default_filters)
            self._log_cache[int(r["chat_id"])] = {
                "enabled": bool(r["enabled"]),
                "log_chat_id": int(r["log_chat_id"]) if r["log_chat_id"] is not None else None,
                "log_chat_title": r["log_chat_title"] or "",
                "topic_id": int(r["topic_id"]) if r["topic_id"] is not None else None,
                "filters": flt,
            }

        for r in await conn.fetch("SELECT * FROM sentinel_changes_cfg"):
            cid = int(r["chat_id"])
            cmd = resolve_command_alias(r["cmd_name"])
            try:
                btns = json.loads(r["buttons_json"] or "[]")
            except Exception:
                btns = []
            self._changes_cache.setdefault(cid, {})[cmd] = {
                "cmd_name": cmd,
                "message_html": r["message_html"] or "",
                "buttons": btns,
                "enabled": bool(r["enabled"]),
            }

    @staticmethod
    def _clean_buttons(buttons: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cleaned = []
        for idx, b in enumerate((buttons or [])[:12]):
            text = str(b.get("text") or "").strip()[:48]
            val = str(b.get("value") or "").strip()[:1000]
            if not text or not val:
                continue
            btype = str(b.get("type") or "url").lower()
            if btype not in VALID_BTN_TYPES:
                btype = "url"
            if btype == "url" and not re.match(r"^(https?://|tg://)", val, re.IGNORECASE):
                continue
            style = str(b.get("style") or "default").lower()
            if style not in VALID_STYLES:
                style = "default"
            emoji = str(b.get("emoji") or "").strip()[:8]
            try:
                row = max(0, min(11, int(b.get("row", idx // 2))))
            except (TypeError, ValueError):
                row = idx // 2
            cleaned.append(
                {
                    "text": text,
                    "type": btype,
                    "value": val,
                    "style": style,
                    "emoji": emoji,
                    "row": row,
                }
            )
        return cleaned

    @staticmethod
    def _clean_cmd(cmd: str) -> str:
        return resolve_command_alias(cmd)

    # --- Known Chats (Shared with sentinel_known_chats) ---
    async def upsert_chat(
        self, chat_id: int, title: str, username: str = "", is_forum: bool = False
    ) -> None:
        if chat_id >= 0:
            return
        self._chats_cache[int(chat_id)] = {
            "chat_id": int(chat_id),
            "title": title or f"Group {chat_id}",
            "chat_type": "supergroup",
            "is_forum": bool(is_forum),
        }
        pool = getattr(self.db, "pool", None)
        if pool:
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO sentinel_known_chats (chat_id, title, username, is_forum, updated_at)
                    VALUES ($1, $2, $3, $4, NOW())
                    ON CONFLICT (chat_id) DO UPDATE SET
                        title = EXCLUDED.title,
                        username = COALESCE(NULLIF(EXCLUDED.username, ''), sentinel_known_chats.username),
                        is_forum = EXCLUDED.is_forum,
                        updated_at = NOW()
                    """,
                    int(chat_id),
                    title or f"Group {chat_id}",
                    username or "",
                    bool(is_forum),
                )

    async def remove_chat(self, chat_id: int) -> None:
        self._chats_cache.pop(int(chat_id), None)

    def list_known_chats(self, exclude_chat_id: Optional[int] = None) -> list[dict[str, Any]]:
        return [
            dict(v)
            for cid, v in self._chats_cache.items()
            if exclude_chat_id is None or int(cid) != int(exclude_chat_id)
        ]

    # --- DM Greeter ---
    def get_dm_greeter(self, chat_id: int) -> dict[str, Any]:
        cached = self._dm_cache.get(int(chat_id))
        if cached:
            return {**cached, "buttons": list(cached.get("buttons") or [])}
        return {
            "enabled_join_request": False,
            "enabled_join": False,
            "auto_approve": False,
            "message_html": DEFAULT_DM_TEXT,
            "buttons": [],
        }

    async def save_dm_greeter(self, chat_id: int, data: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_dm_greeter(chat_id)
        merged = {
            "enabled_join_request": bool(data.get("enabled_join_request", cur["enabled_join_request"])),
            "enabled_join": bool(data.get("enabled_join", cur["enabled_join"])),
            "auto_approve": bool(data.get("auto_approve", cur["auto_approve"])),
            "message_html": str(data.get("message_html", cur["message_html"])).strip() or DEFAULT_DM_TEXT,
            "buttons": self._clean_buttons(data["buttons"]) if "buttons" in data else cur["buttons"],
        }
        self._dm_cache[int(chat_id)] = merged
        pool = getattr(self.db, "pool", None)
        if pool:
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO sentinel_dm_greeter
                        (chat_id, enabled_join_request, enabled_join, auto_approve, message_html, buttons_json, updated_at)
                    VALUES ($1, $2, $3, $4, $5, $6, NOW())
                    ON CONFLICT (chat_id) DO UPDATE SET
                        enabled_join_request = EXCLUDED.enabled_join_request,
                        enabled_join = EXCLUDED.enabled_join,
                        auto_approve = EXCLUDED.auto_approve,
                        message_html = EXCLUDED.message_html,
                        buttons_json = EXCLUDED.buttons_json,
                        updated_at = NOW()
                    """,
                    int(chat_id),
                    merged["enabled_join_request"],
                    merged["enabled_join"],
                    merged["auto_approve"],
                    merged["message_html"],
                    json.dumps(merged["buttons"]),
                )
        return self.get_dm_greeter(chat_id)

    # --- Secondary Log Group ---
    def get_log_link(self, chat_id: int) -> dict[str, Any]:
        default_filters = {"moderation": True, "commands": True, "joins": True, "settings": True}
        cached = self._log_cache.get(int(chat_id))
        if cached:
            return {**cached, "filters": {**default_filters, **(cached.get("filters") or {})}}
        return {
            "enabled": False,
            "log_chat_id": None,
            "log_chat_title": "",
            "topic_id": None,
            "filters": default_filters,
        }

    async def save_log_link(self, chat_id: int, data: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_log_link(chat_id)
        log_chat_id = data.get("log_chat_id", cur["log_chat_id"])
        if log_chat_id in ("", 0):
            log_chat_id = None
        elif log_chat_id is not None:
            log_chat_id = int(log_chat_id)
            if log_chat_id == int(chat_id):
                raise ValueError("Secondary log group must be different from the main group.")

        topic_id = data.get("topic_id", cur["topic_id"])
        if topic_id in ("", 0, None):
            topic_id = None
        else:
            topic_id = int(topic_id)

        filters = {**cur["filters"], **(data.get("filters") or {})}
        enabled = bool(data.get("enabled", cur["enabled"])) if log_chat_id else False
        title = str(data.get("log_chat_title", cur["log_chat_title"]) or "")

        saved = {
            "enabled": enabled,
            "log_chat_id": log_chat_id,
            "log_chat_title": title,
            "topic_id": topic_id,
            "filters": filters,
        }
        self._log_cache[int(chat_id)] = saved
        pool = getattr(self.db, "pool", None)
        if pool:
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO sentinel_log_links
                        (chat_id, enabled, log_chat_id, log_chat_title, topic_id, filters_json, updated_at)
                    VALUES ($1, $2, $3, $4, $5, $6, NOW())
                    ON CONFLICT (chat_id) DO UPDATE SET
                        enabled = EXCLUDED.enabled,
                        log_chat_id = EXCLUDED.log_chat_id,
                        log_chat_title = EXCLUDED.log_chat_title,
                        topic_id = EXCLUDED.topic_id,
                        filters_json = EXCLUDED.filters_json,
                        updated_at = NOW()
                    """,
                    int(chat_id),
                    enabled,
                    log_chat_id,
                    title,
                    topic_id,
                    json.dumps(filters),
                )
        return self.get_log_link(chat_id)

    def is_any_log_destination(self, chat_id: int) -> bool:
        cid = int(chat_id)
        return any(
            v.get("enabled") and v.get("log_chat_id") == cid
            for v in self._log_cache.values()
        )

    # --- /changes Custom Messages & Buttons (Sync Reads for Middleware) ---
    def list_changes(self, chat_id: int) -> list[dict[str, Any]]:
        saved = self._changes_cache.get(int(chat_id), {})
        out = []
        seen = set()
        for cmd, desc in DEFAULT_CHANGES_COMMANDS:
            seen.add(cmd)
            raw = saved.get(cmd)
            item = (
                {**raw, "buttons": list(raw.get("buttons") or [])}
                if raw
                else {"cmd_name": cmd, "message_html": "", "buttons": [], "enabled": True}
            )
            item["label"] = desc
            out.append(item)

        for cmd, raw in sorted(saved.items()):
            if cmd not in seen:
                item = {**raw, "buttons": list(raw.get("buttons") or []), "label": f"Custom /{cmd}"}
                out.append(item)
        return out

    def get_change(self, chat_id: int, cmd_name: str) -> dict[str, Any]:
        cmd = self._clean_cmd(cmd_name)
        raw = self._changes_cache.get(int(chat_id), {}).get(cmd)
        if raw:
            return {**raw, "buttons": list(raw.get("buttons") or [])}
        return {"cmd_name": cmd, "message_html": "", "buttons": [], "enabled": True}

    async def save_change(self, chat_id: int, cmd_name: str, data: dict[str, Any]) -> dict[str, Any]:
        cmd = self._clean_cmd(cmd_name)
        if not cmd:
            raise ValueError("Invalid command name.")
        cur = self.get_change(chat_id, cmd)
        msg_html = str(data.get("message_html", cur["message_html"]))
        buttons = self._clean_buttons(data["buttons"]) if "buttons" in data else cur["buttons"]
        enabled = bool(data.get("enabled", cur["enabled"]))

        item = {
            "cmd_name": cmd,
            "message_html": msg_html,
            "buttons": buttons,
            "enabled": enabled,
        }
        self._changes_cache.setdefault(int(chat_id), {})[cmd] = item
        pool = getattr(self.db, "pool", None)
        if pool:
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO sentinel_changes_cfg (chat_id, cmd_name, message_html, buttons_json, enabled, updated_at)
                    VALUES ($1, $2, $3, $4, $5, NOW())
                    ON CONFLICT (chat_id, cmd_name) DO UPDATE SET
                        message_html = EXCLUDED.message_html,
                        buttons_json = EXCLUDED.buttons_json,
                        enabled = EXCLUDED.enabled,
                        updated_at = NOW()
                    """,
                    int(chat_id),
                    cmd,
                    msg_html,
                    json.dumps(buttons),
                    enabled,
                )
        return self.get_change(chat_id, cmd)

    async def delete_change(self, chat_id: int, cmd_name: str) -> None:
        cmd = self._clean_cmd(cmd_name)
        self._changes_cache.get(int(chat_id), {}).pop(cmd, None)
        pool = getattr(self.db, "pool", None)
        if pool:
            async with pool.acquire() as conn:
                await conn.execute(
                    "DELETE FROM sentinel_changes_cfg WHERE chat_id = $1 AND cmd_name = $2",
                    int(chat_id),
                    cmd,
                )


# =========================================================
# TEMPLATE RENDERING, DM GREETER HELPER & LOG FORWARDER
# =========================================================
def render_template(
    template: str,
    *,
    user_id: int,
    first_name: str,
    full_name: str,
    username: Optional[str],
    chat_title: str,
) -> str:
    safe_first = html.escape(first_name or "Member")
    safe_full = html.escape(full_name or safe_first)
    safe_chat = html.escape(chat_title or "this group")
    mention = f'<a href="tg://user?id={user_id}">{safe_full}</a>'
    handle = f"@{html.escape(username)}" if username else mention

    rendered = template or DEFAULT_DM_TEXT
    for k, v in (
        ("{mention}", mention),
        ("{first_name}", safe_first),
        ("{first}", safe_first),
        ("{fullname}", safe_full),
        ("{name}", safe_full),
        ("{user}", mention),
        ("{username}", handle),
        ("{chat}", safe_chat),
        ("{id}", str(user_id)),
    ):
        rendered = rendered.replace(k, v)
    return emojify_html(rendered, tier="prem")


async def send_member_join_dm_if_enabled(
    bot: Bot, store: FeaturesStore, chat_id: int, chat_title: str, user: User
) -> None:
    """Called from main.py's chat_member middleware so sentinel_rose is never blocked."""
    cfg = store.get_dm_greeter(chat_id)
    if not cfg["enabled_join"]:
        return
    body = render_template(
        cfg["message_html"],
        user_id=user.id,
        first_name=user.first_name,
        full_name=user.full_name,
        username=user.username,
        chat_title=chat_title or "the group",
    )
    kb = build_custom_keyboard(cfg["buttons"], chat_id=chat_id, scope="dm")
    try:
        await bot.send_message(
            chat_id=user.id,
            text=body,
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
            disable_web_page_preview=True,
        )
    except (TelegramForbiddenError, TelegramBadRequest):
        pass


def _classify_log_category(text: str) -> str:
    low = re.sub(r"<[^>]+>", " ", text or "").lower()
    if any(k in low for k in ("warning", "warn", "muted", "unmuted", "banned", "unbanned", "kicked", "blacklist", "locked", "unlocked", "report")):
        return "moderation"
    if any(k in low for k in ("welcome", "goodbye", "joined", "join request", "dm greet")):
        return "joins"
    if any(k in low for k in ("settings", "disabled", "enabled", "auto-tag", "synced", "imported")):
        return "settings"
    return "commands"


def _make_log_forwarder(store: FeaturesStore):
    async def forward_to_secondary_log(bot: Bot, method: Any, result: Any) -> None:
        if is_in_log_forward():
            return
        raw_cid = getattr(method, "chat_id", None)
        try:
            src_chat_id = int(raw_cid) if raw_cid is not None else 0
        except (TypeError, ValueError):
            return
        if src_chat_id >= 0 or store.is_any_log_destination(src_chat_id):
            return

        cfg = store.get_log_link(src_chat_id)
        if not cfg["enabled"] or not cfg["log_chat_id"]:
            return

        dest_chat_id = int(cfg["log_chat_id"])
        if dest_chat_id == src_chat_id:
            return

        raw_text = getattr(method, "text", None) or getattr(method, "caption", None) or ""
        category = _classify_log_category(raw_text)
        if not cfg["filters"].get(category, True):
            return

        msg_id = getattr(result, "message_id", None)
        if not msg_id:
            return

        kwargs: dict[str, Any] = {}
        if cfg["topic_id"]:
            kwargs["message_thread_id"] = int(cfg["topic_id"])

        try:
            await bot.forward_message(
                chat_id=dest_chat_id,
                from_chat_id=src_chat_id,
                message_id=msg_id,
                **kwargs,
            )
        except TelegramBadRequest:
            try:
                await bot.copy_message(
                    chat_id=dest_chat_id,
                    from_chat_id=src_chat_id,
                    message_id=msg_id,
                    **kwargs,
                )
            except Exception as e:
                log.debug("Mirror log copy failed for chat %s: %s", src_chat_id, e)
        except Exception as e:
            log.debug("Forward log failed for chat %s: %s", src_chat_id, e)

    return forward_to_secondary_log


async def _send_direct_log(bot: Bot, store: FeaturesStore, src_chat_id: int, category: str, text_html: str) -> None:
    cfg = store.get_log_link(src_chat_id)
    if not cfg["enabled"] or not cfg["log_chat_id"] or not cfg["filters"].get(category, True):
        return
    kwargs: dict[str, Any] = {"parse_mode": ParseMode.HTML}
    if cfg["topic_id"]:
        kwargs["message_thread_id"] = int(cfg["topic_id"])
    tok = enter_log_forward()
    try:
        await bot.send_message(int(cfg["log_chat_id"]), text_html, **kwargs)
    except Exception as e:
        log.debug("Direct log send failed: %s", e)
    finally:
        exit_log_forward(tok)


# =========================================================
# SHARED ADMIN PERMISSION CHECK
# =========================================================
async def _is_admin(bot: Bot, sentinel_db: Any, chat_id: int, user_id: int) -> bool:
    owners = _parse_id_set("OWNER_ID") | _parse_id_set("AUTHORIZED_IDS")
    if int(user_id) in owners:
        return True
    try:
        m = await bot.get_chat_member(chat_id, user_id)
        st = getattr(m.status, "value", str(m.status)).lower()
        if st in {"creator", "administrator"}:
            return True
    except Exception:
        pass
    if sentinel_db and callable(getattr(sentinel_db, "is_rose_admin", None)):
        try:
            return bool(await sentinel_db.is_rose_admin(chat_id, user_id))
        except Exception:
            pass
    return False


# =========================================================
# BOT ROUTER: DM JOIN REQUESTS, cbtn:*, /changes & CUSTOM CMDS
# =========================================================
def create_features_router(store: FeaturesStore, sentinel_db: Any = None) -> Router:
    router = Router(name="sentinel_studio_features")
    register_changes_provider(store.get_change)

    pending_edit: dict[tuple[int, int], dict[str, Any]] = {}

    def _get_session(chat_id: int, user_id: int) -> Optional[dict[str, Any]]:
        s = pending_edit.get((chat_id, user_id))
        if not s:
            return None
        if s.get("exp", 0) < time.time():
            pending_edit.pop((chat_id, user_id), None)
            return None
        return s

    router.has_session = lambda cid, uid: bool(_get_session(cid, uid))

    def _extract_cmd(msg: Message) -> str:
        txt = (msg.text or "").strip()
        if not txt.startswith("/"):
            return ""
        return resolve_command_alias(txt.split()[0].lstrip("/").split("@")[0])

    # --- Track bot membership for the Mini App Log Group picker ---
    @router.my_chat_member()
    async def on_bot_membership(event: ChatMemberUpdated):
        chat = event.chat
        if chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
            return
        new_st = getattr(event.new_chat_member.status, "value", str(event.new_chat_member.status)).lower()
        if new_st in {"left", "kicked"}:
            await store.remove_chat(chat.id)
        else:
            await store.upsert_chat(
                chat.id,
                chat.title or f"Group {chat.id}",
                chat.username or "",
                bool(getattr(chat, "is_forum", False)),
            )

    # --- DM Greeter: Join Request (works even if user never started bot) ---
    @router.chat_join_request()
    async def on_join_request(req: ChatJoinRequest, bot: Bot):
        chat = req.chat
        user = req.from_user
        await store.upsert_chat(
            chat.id,
            chat.title or f"Group {chat.id}",
            chat.username or "",
            bool(getattr(chat, "is_forum", False)),
        )

        cfg = store.get_dm_greeter(chat.id)
        if not cfg["enabled_join_request"]:
            return

        body = render_template(
            cfg["message_html"],
            user_id=user.id,
            first_name=user.first_name,
            full_name=user.full_name,
            username=user.username,
            chat_title=chat.title or "the group",
        )
        kb = build_custom_keyboard(cfg["buttons"], chat_id=chat.id, scope="dm")

        dm_sent = False
        try:
            await bot.send_message(
                chat_id=req.user_chat_id,
                text=body,
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
                disable_web_page_preview=True,
            )
            dm_sent = True
        except (TelegramForbiddenError, TelegramBadRequest) as e:
            log.debug("Join request DM skipped for %s: %s", user.id, e)

        if cfg["auto_approve"]:
            try:
                await bot.approve_chat_join_request(chat.id, user.id)
            except Exception as e:
                log.debug("Auto-approve failed for %s: %s", user.id, e)

        status_line = "DM delivered" if dm_sent else "DM blocked"
        if cfg["auto_approve"]:
            status_line += " · Auto-approved"
        log_card = (
            f"{ce('👋', tier='prem')} <b>Join Request</b>\n"
            f"┌ {ce('👤', tier='outline')} <a href=\"tg://user?id={user.id}\">{html.escape(user.full_name)}</a> <code>{user.id}</code>\n"
            f"└ {ce('📝', tier='outline')} {status_line}"
        )
        await _send_direct_log(bot, store, chat.id, "joins", log_card)

    # --- Custom Action Button Handler (cbtn:<scope>:<chat_id>:<idx>) ---
    @router.callback_query(F.data.startswith("cbtn:"))
    async def on_custom_button(cb: CallbackQuery, bot: Bot):
        parts = (cb.data or "").split(":", 3)
        if len(parts) != 4:
            return await cb.answer()
        _, scope, raw_cid, raw_idx = parts
        try:
            chat_id = int(raw_cid)
            idx = int(raw_idx)
        except ValueError:
            return await cb.answer()

        if scope == "dm":
            buttons = store.get_dm_greeter(chat_id)["buttons"]
        elif scope.startswith("cmd_"):
            buttons = store.get_change(chat_id, scope[4:])["buttons"]
        else:
            return await cb.answer()

        if idx < 0 or idx >= len(buttons):
            return await cb.answer("This button is no longer active.", show_alert=True)

        spec = buttons[idx]
        user = cb.from_user
        rendered = render_template(
            spec["value"],
            user_id=user.id,
            first_name=user.first_name,
            full_name=user.full_name,
            username=user.username,
            chat_title=(cb.message.chat.title if cb.message and cb.message.chat.title else "the group"),
        )

        if spec["type"] == "popup":
            plain = re.sub(r"<[^>]+>", "", rendered)
            return await cb.answer(plain[:200], show_alert=True)

        await cb.answer()
        if cb.message:
            await cb.message.answer(rendered, parse_mode=ParseMode.HTML, disable_web_page_preview=True)

    # --- Direct Custom Command Handler (/rules, /help, /links, etc.) ---
    def _is_direct_custom_cmd(msg: Message) -> bool:
        if msg.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP} or not msg.text:
            return False
        cmd = _extract_cmd(msg)
        if not cmd or cmd in BUILTIN_HANDLED_CMDS:
            return False
        cfg = store.get_change(msg.chat.id, cmd)
        if not cfg.get("enabled", True):
            return False
        return bool((cfg.get("message_html") or "").strip() or cfg.get("buttons"))

    @router.message(_is_direct_custom_cmd)
    async def on_direct_custom_command(msg: Message):
        cmd = _extract_cmd(msg)
        cfg = store.get_change(msg.chat.id, cmd)
        clear_chat_command(msg.chat.id)

        replied = (
            msg.reply_to_message.from_user
            if msg.reply_to_message and msg.reply_to_message.from_user
            else None
        )
        target = replied or msg.from_user
        body = render_template(
            (cfg.get("message_html") or "").strip() or f"<b>/{html.escape(cmd)}</b>",
            user_id=target.id if target else 0,
            first_name=target.first_name if target else "Member",
            full_name=target.full_name if target else "Member",
            username=target.username if target else None,
            chat_title=msg.chat.title or "this group",
        )
        kb = build_custom_keyboard(cfg["buttons"], chat_id=msg.chat.id, scope=f"cmd_{cmd}")

        # Temporarily clear command context so SentinelUIMiddleware does not append buttons twice
        tok = set_command_context(None)
        try:
            await msg.reply(body, parse_mode=ParseMode.HTML, reply_markup=kb, disable_web_page_preview=True)
        finally:
            reset_command_context(tok)

    # --- /changes Command & Inline Button/Color Builder ---
    def _changes_home_kb(chat_id: int) -> InlineKeyboardMarkup:
        items = store.list_changes(chat_id)
        rows = []
        row = []
        for it in items[:12]:
            cnt = len(it["buttons"])
            badge = f" ({cnt})" if cnt else ""
            row.append(
                styled_button(
                    f"/{it['cmd_name']}{badge}",
                    emoji="⚙",
                    callback_data=f"chui:open:{chat_id}:{it['cmd_name']}",
                )
            )
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        rows.append([
            styled_button("DM Greeter", emoji="💬", style="primary", callback_data=f"chui:open:{chat_id}:__dm__"),
            styled_button("Close", emoji="✖", callback_data="chui:close"),
        ])
        return InlineKeyboardMarkup(inline_keyboard=rows)

    def _changes_item_card(chat_id: int, target: str) -> tuple[str, InlineKeyboardMarkup]:
        is_dm = target == "__dm__"
        if is_dm:
            cfg = store.get_dm_greeter(chat_id)
            title = "DM Greeter"
            msg_html = cfg["message_html"]
            btns = cfg["buttons"]
        else:
            cfg = store.get_change(chat_id, target)
            title = f"/{cfg['cmd_name']}"
            msg_html = cfg["message_html"] or "<i>Using default bot message</i>"
            btns = cfg["buttons"]

        preview_snippet = html.escape(re.sub(r"<[^>]+>", "", msg_html)[:110]) or "Not set"
        btn_lines = (
            "\n".join(
                f"  {i + 1}. <b>{html.escape(b['text'])}</b> · <code>{b['style']}</code> ({b['type']})"
                for i, b in enumerate(btns)
            )
            if btns
            else "  <i>No custom buttons attached</i>"
        )
        card = (
            f"{ce('✨', tier='prem')} <b>{html.escape(title)} · Customizer</b>\n"
            f"┌ {ce('📝', tier='outline')} {preview_snippet}\n"
            f"├ {ce('🔗', tier='outline')} <b>Buttons ({len(btns)}):</b>\n{btn_lines}\n"
            f"└ {ce('💎', tier='outline')} Manage full layout anytime in Mini App Studio"
        )
        kb_rows = [
            [
                styled_button("Edit Message", emoji="📝", style="primary", callback_data=f"chui:msg:{chat_id}:{target}"),
                styled_button("Add Button", emoji="🔗", style="success", callback_data=f"chui:addbtn:{chat_id}:{target}"),
            ],
            [
                styled_button("Preview", emoji="💎", callback_data=f"chui:prev:{chat_id}:{target}"),
                styled_button("Clear Buttons", emoji="🗑", style="danger", callback_data=f"chui:clrbtn:{chat_id}:{target}"),
            ],
            [
                styled_button("Back", emoji="✖", callback_data=f"chui:home:{chat_id}"),
            ],
        ]
        return card, InlineKeyboardMarkup(inline_keyboard=kb_rows)

    @router.message(Command("changes"))
    async def cmd_changes(msg: Message, bot: Bot):
        if not msg.from_user:
            return
        if msg.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
            return await msg.reply(
                "Run <code>/changes</code> inside your group (or manage everything in the Mini App Studio).",
                parse_mode=ParseMode.HTML,
            )
        await store.upsert_chat(
            msg.chat.id,
            msg.chat.title or f"Group {msg.chat.id}",
            msg.chat.username or "",
            bool(getattr(msg.chat, "is_forum", False)),
        )
        if not await _is_admin(bot, sentinel_db, msg.chat.id, msg.from_user.id):
            return await msg.reply("Only group admins can customize messages and buttons.")

        text = (
            f"{ce('✨', tier='prem')} <b>Sentinel Customizer (/changes)</b>\n"
            f"┌ {ce('📝', tier='outline')} Pick any command or DM Greeter below\n"
            f"└ {ce('🔗', tier='outline')} Add custom text, premium emojis &amp; colored buttons"
        )
        await msg.reply(text, parse_mode=ParseMode.HTML, reply_markup=_changes_home_kb(msg.chat.id))

    @router.callback_query(F.data.startswith("chui:"))
    async def on_changes_ui(cb: CallbackQuery, bot: Bot):
        if not cb.message or not cb.from_user:
            return await cb.answer()
        parts = (cb.data or "").split(":")
        action = parts[1] if len(parts) > 1 else ""
        if action == "close":
            pending_edit.pop((cb.message.chat.id, cb.from_user.id), None)
            try:
                await cb.message.delete()
            except Exception:
                await cb.message.edit_reply_markup(reply_markup=None)
            return await cb.answer()

        chat_id = int(parts[2])
        if not await _is_admin(bot, sentinel_db, chat_id, cb.from_user.id):
            return await cb.answer("Admins only.", show_alert=True)

        if action == "home":
            pending_edit.pop((chat_id, cb.from_user.id), None)
            text = (
                f"{ce('✨', tier='prem')} <b>Sentinel Customizer (/changes)</b>\n"
                f"┌ {ce('📝', tier='outline')} Pick any command or DM Greeter below\n"
                f"└ {ce('🔗', tier='outline')} Add custom text, premium emojis &amp; colored buttons"
            )
            await cb.message.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=_changes_home_kb(chat_id))
            return await cb.answer()

        target = parts[3] if len(parts) > 3 else ""

        if action == "open":
            card, kb = _changes_item_card(chat_id, target)
            await cb.message.edit_text(card, parse_mode=ParseMode.HTML, reply_markup=kb)
            return await cb.answer()

        if action == "msg":
            pending_edit[(chat_id, cb.from_user.id)] = {"mode": "msg", "target": target, "exp": time.time() + 300}
            await cb.message.edit_text(
                f"{ce('📝', tier='prem')} <b>Send your new message now</b>\n"
                f"┌ {ce('💎', tier='outline')} Premium emojis &amp; HTML formatting are preserved\n"
                f"└ {ce('📌', tier='outline')} Variables: <code>{{mention}}</code> <code>{{first_name}}</code> <code>{{chat}}</code>",
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[[styled_button("Cancel", emoji="✖", callback_data=f"chui:open:{chat_id}:{target}")]]
                ),
            )
            return await cb.answer("Send the new message in chat.")

        if action == "addbtn":
            pending_edit[(chat_id, cb.from_user.id)] = {"mode": "btn_spec", "target": target, "exp": time.time() + 300}
            await cb.message.edit_text(
                f"{ce('🔗', tier='prem')} <b>Add a Button</b>\n"
                f"┌ {ce('📝', tier='outline')} Reply with: <code>Label | https://link.com</code>\n"
                f"├ {ce('💬', tier='outline')} Or for a popup/message: <code>Rules | Be respectful!</code>\n"
                f"└ {ce('💎', tier='outline')} Next tap picks the button color",
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[[styled_button("Cancel", emoji="✖", callback_data=f"chui:open:{chat_id}:{target}")]]
                ),
            )
            return await cb.answer("Send: Label | URL or message")

        if action == "color":
            style = parts[4] if len(parts) > 4 else "default"
            sess = _get_session(chat_id, cb.from_user.id)
            if not sess or sess.get("mode") != "btn_color":
                return await cb.answer("Session expired. Tap Add Button again.", show_alert=True)
            draft = sess["draft"]
            draft["style"] = style if style in VALID_STYLES else "default"
            if target == "__dm__":
                cfg = store.get_dm_greeter(chat_id)
                btns = list(cfg["buttons"])
                draft["row"] = len(btns) // 2
                btns.append(draft)
                await store.save_dm_greeter(chat_id, {"buttons": btns})
            else:
                cfg = store.get_change(chat_id, target)
                btns = list(cfg["buttons"])
                draft["row"] = len(btns) // 2
                btns.append(draft)
                await store.save_change(chat_id, target, {"buttons": btns})
            pending_edit.pop((chat_id, cb.from_user.id), None)
            card, kb = _changes_item_card(chat_id, target)
            await cb.message.edit_text(card, parse_mode=ParseMode.HTML, reply_markup=kb)
            return await cb.answer("Button added!")

        if action == "clrbtn":
            if target == "__dm__":
                await store.save_dm_greeter(chat_id, {"buttons": []})
            else:
                await store.save_change(chat_id, target, {"buttons": []})
            card, kb = _changes_item_card(chat_id, target)
            await cb.message.edit_text(card, parse_mode=ParseMode.HTML, reply_markup=kb)
            return await cb.answer("Buttons cleared.")

        if action == "prev":
            is_dm = target == "__dm__"
            cfg = store.get_dm_greeter(chat_id) if is_dm else store.get_change(chat_id, target)
            scope = "dm" if is_dm else f"cmd_{cfg['cmd_name']}"
            body = render_template(
                cfg["message_html"] or f"Preview for <b>/{target}</b>",
                user_id=cb.from_user.id,
                first_name=cb.from_user.first_name,
                full_name=cb.from_user.full_name,
                username=cb.from_user.username,
                chat_title=cb.message.chat.title or "Your Group",
            )
            kb = build_custom_keyboard(cfg["buttons"], chat_id=chat_id, scope=scope)
            await cb.message.answer(body, parse_mode=ParseMode.HTML, reply_markup=kb, disable_web_page_preview=True)
            return await cb.answer("Preview sent.")

        await cb.answer()

    @router.message(
        F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
        F.text,
        lambda m: bool(m.from_user and _get_session(m.chat.id, m.from_user.id)),
    )
    async def on_changes_input(msg: Message):
        if not msg.from_user or not msg.text or msg.text.startswith("/"):
            return
        sess = _get_session(msg.chat.id, msg.from_user.id)
        if not sess:
            return

        target = sess["target"]
        if sess["mode"] == "msg":
            raw_html = getattr(msg, "html_text", None) or html.escape(msg.text)
            if target == "__dm__":
                await store.save_dm_greeter(msg.chat.id, {"message_html": raw_html})
            else:
                await store.save_change(msg.chat.id, target, {"message_html": raw_html})
            pending_edit.pop((msg.chat.id, msg.from_user.id), None)
            card, kb = _changes_item_card(msg.chat.id, target)
            await msg.reply(card, parse_mode=ParseMode.HTML, reply_markup=kb)
            return

        if sess["mode"] == "btn_spec":
            if "|" not in msg.text:
                return await msg.reply(
                    "Use format: <code>Label | https://link.com</code> or <code>Label | Popup message</code>",
                    parse_mode=ParseMode.HTML,
                )
            label, val = [x.strip() for x in msg.text.split("|", 1)]
            if not label or not val:
                return await msg.reply("Both label and value are required.")
            if re.match(r"^(https?://|tg://)", val, re.IGNORECASE):
                btype = "url"
            elif val.lower().startswith("msg:"):
                btype = "message"
                val = val[4:].strip()
            else:
                btype = "popup"

            sess["mode"] = "btn_color"
            sess["draft"] = {"text": label[:48], "type": btype, "value": val[:1000], "style": "default", "emoji": ""}
            sess["exp"] = time.time() + 300

            color_kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        styled_button("Primary", emoji="💎", style="primary", callback_data=f"chui:color:{msg.chat.id}:{target}:primary"),
                        styled_button("Success", emoji="✅", style="success", callback_data=f"chui:color:{msg.chat.id}:{target}:success"),
                    ],
                    [
                        styled_button("Danger", emoji="🚫", style="danger", callback_data=f"chui:color:{msg.chat.id}:{target}:danger"),
                        styled_button("Default Dark", emoji="⚙", callback_data=f"chui:color:{msg.chat.id}:{target}:default"),
                    ],
                ]
            )
            await msg.reply(
                f"{ce('💎', tier='prem')} <b>Choose Button Color</b>\n"
                f"└ {ce('🔗', tier='outline')} <b>{html.escape(label)}</b> ({btype})",
                parse_mode=ParseMode.HTML,
                reply_markup=color_kb,
            )

    return router


# =========================================================
# FASTAPI MINI APP STUDIO API ROUTES
# =========================================================
def _verify_init_data(init_data: str, bot_token: str) -> dict[str, Any]:
    if not init_data:
        raise HTTPException(status_code=401, detail="Open inside Telegram Mini App.")
    parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed.pop("hash", None)
    if not received_hash:
        raise HTTPException(status_code=401, detail="Invalid Telegram auth data.")
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calc_hash = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc_hash, received_hash):
        raise HTTPException(status_code=401, detail="Auth signature mismatch.")
    auth_date = int(parsed.get("auth_date", "0") or 0)
    if auth_date and abs(time.time() - auth_date) > 86400:
        raise HTTPException(status_code=401, detail="Session expired. Reopen Mini App.")
    try:
        return json.loads(parsed.get("user", "{}"))
    except Exception:
        raise HTTPException(status_code=401, detail="Malformed Telegram user.")


class ButtonSpecModel(BaseModel):
    text: str
    type: str = "url"
    value: str
    style: str = "default"
    emoji: str = ""
    row: int = 0


class DmGreeterPayload(BaseModel):
    chat_id: int
    enabled_join_request: Optional[bool] = None
    enabled_join: Optional[bool] = None
    auto_approve: Optional[bool] = None
    message_html: Optional[str] = None
    buttons: Optional[list[ButtonSpecModel]] = None


class LogGroupPayload(BaseModel):
    chat_id: int
    enabled: Optional[bool] = None
    log_chat_id: Optional[int] = None
    topic_id: Optional[int] = None
    filters: Optional[dict[str, bool]] = None
    unlink: bool = False


class ChangeCmdPayload(BaseModel):
    chat_id: int
    cmd_name: str
    message_html: Optional[str] = None
    buttons: Optional[list[ButtonSpecModel]] = None
    enabled: Optional[bool] = None
    delete: bool = False


class ChatIdOnly(BaseModel):
    chat_id: int
    cmd_name: Optional[str] = Field(default=None)


def create_features_api_router(store: FeaturesStore, bot: Bot, sentinel_db: Any = None) -> APIRouter:
    api = APIRouter(prefix="/api/miniapp/studio", tags=["sentinel-studio"])

    async def _require_admin(chat_id: int, init_data: str) -> dict[str, Any]:
        user = _verify_init_data(init_data, bot.token)
        uid = int(user.get("id", 0))
        if not uid or not await _is_admin(bot, sentinel_db, chat_id, uid):
            raise HTTPException(status_code=403, detail="Admin permissions required.")
        return user

    @api.get("/overview")
    async def studio_overview(
        chat_id: int = Query(...),
        x_telegram_init_data: str = Header(default=""),
    ):
        await _require_admin(chat_id, x_telegram_init_data)
        return {
            "dm_greeter": store.get_dm_greeter(chat_id),
            "log_group": store.get_log_link(chat_id),
            "candidate_log_chats": store.list_known_chats(exclude_chat_id=chat_id),
            "changes": store.list_changes(chat_id),
        }

    @api.post("/dm-greeter")
    async def update_dm_greeter(
        payload: DmGreeterPayload,
        x_telegram_init_data: str = Header(default=""),
    ):
        await _require_admin(payload.chat_id, x_telegram_init_data)
        patch = payload.model_dump(exclude_none=True, exclude={"chat_id"})
        if "buttons" in patch:
            patch["buttons"] = [b.model_dump() for b in payload.buttons or []]
        saved = await store.save_dm_greeter(payload.chat_id, patch)
        return {"dm_greeter": saved}

    @api.post("/dm-greeter/test")
    async def test_dm_greeter(
        payload: ChatIdOnly,
        x_telegram_init_data: str = Header(default=""),
    ):
        user = await _require_admin(payload.chat_id, x_telegram_init_data)
        cfg = store.get_dm_greeter(payload.chat_id)
        try:
            chat_obj = await bot.get_chat(payload.chat_id)
            chat_title = chat_obj.title or "Your Group"
        except Exception:
            chat_title = "Your Group"

        body = render_template(
            cfg["message_html"],
            user_id=int(user["id"]),
            first_name=user.get("first_name", "Admin"),
            full_name=f"{user.get('first_name', 'Admin')} {user.get('last_name', '')}".strip(),
            username=user.get("username"),
            chat_title=chat_title,
        )
        kb = build_custom_keyboard(cfg["buttons"], chat_id=payload.chat_id, scope="dm")
        try:
            await bot.send_message(
                chat_id=int(user["id"]),
                text=body,
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        except TelegramForbiddenError:
            raise HTTPException(status_code=400, detail="Start the bot in DM first (/start) to receive test previews.")
        except TelegramBadRequest as e:
            raise HTTPException(status_code=400, detail=f"Preview failed: {e.message}")
        return {"ok": True, "message": "Test DM sent to your chat with Sentinel!"}

    @api.post("/log-group")
    async def update_log_group(
        payload: LogGroupPayload,
        x_telegram_init_data: str = Header(default=""),
    ):
        await _require_admin(payload.chat_id, x_telegram_init_data)
        if payload.unlink:
            saved = await store.save_log_link(
                payload.chat_id,
                {"enabled": False, "log_chat_id": None, "log_chat_title": "", "topic_id": None},
            )
            return {"log_group": saved}

        patch = payload.model_dump(exclude_none=True, exclude={"chat_id", "unlink"})
        if payload.log_chat_id is not None:
            try:
                dest = await bot.get_chat(int(payload.log_chat_id))
                patch["log_chat_title"] = dest.title or f"Group {dest.id}"
                await store.upsert_chat(
                    dest.id,
                    patch["log_chat_title"],
                    getattr(dest, "username", "") or "",
                    bool(getattr(dest, "is_forum", False)),
                )
            except Exception as e:
                raise HTTPException(
                    status_code=400,
                    detail=f"Bot cannot reach group {payload.log_chat_id}. Add Sentinel there as admin first. ({e})",
                )
        try:
            saved = await store.save_log_link(payload.chat_id, patch)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {"log_group": saved}

    @api.post("/log-group/test")
    async def test_log_group(
        payload: ChatIdOnly,
        x_telegram_init_data: str = Header(default=""),
    ):
        user = await _require_admin(payload.chat_id, x_telegram_init_data)
        cfg = store.get_log_link(payload.chat_id)
        if not cfg["log_chat_id"]:
            raise HTTPException(status_code=400, detail="Link a secondary log group first.")
        kwargs: dict[str, Any] = {"parse_mode": ParseMode.HTML}
        if cfg["topic_id"]:
            kwargs["message_thread_id"] = int(cfg["topic_id"])
        text = (
            f"{ce('✅', tier='prem')} <b>Secondary Log Group Connected</b>\n"
            f"┌ {ce('🔗', tier='outline')} Source Chat: <code>{payload.chat_id}</code>\n"
            f"└ {ce('💎', tier='outline')} Tested by: {html.escape(user.get('first_name', 'Admin'))}"
        )
        tok = enter_log_forward()
        try:
            await bot.send_message(int(cfg["log_chat_id"]), text, **kwargs)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Could not post to log group: {e}")
        finally:
            exit_log_forward(tok)
        return {"ok": True, "message": "Test log posted to secondary group!"}

    @api.post("/changes")
    async def update_change_cmd(
        payload: ChangeCmdPayload,
        x_telegram_init_data: str = Header(default=""),
    ):
        await _require_admin(payload.chat_id, x_telegram_init_data)
        if payload.delete:
            await store.delete_change(payload.chat_id, payload.cmd_name)
            return {"changes": store.list_changes(payload.chat_id)}
        patch = payload.model_dump(exclude_none=True, exclude={"chat_id", "cmd_name", "delete"})
        if "buttons" in patch:
            patch["buttons"] = [b.model_dump() for b in payload.buttons or []]
        try:
            await store.save_change(payload.chat_id, payload.cmd_name, patch)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return {"changes": store.list_changes(payload.chat_id)}

    @api.post("/changes/preview")
    async def preview_change_cmd(
        payload: ChatIdOnly,
        x_telegram_init_data: str = Header(default=""),
    ):
        user = await _require_admin(payload.chat_id, x_telegram_init_data)
        if not payload.cmd_name:
            raise HTTPException(status_code=400, detail="Command name required.")
        cfg = store.get_change(payload.chat_id, payload.cmd_name)
        body = render_template(
            cfg["message_html"] or f"Preview for <b>/{cfg['cmd_name']}</b>",
            user_id=int(user["id"]),
            first_name=user.get("first_name", "Admin"),
            full_name=f"{user.get('first_name', 'Admin')} {user.get('last_name', '')}".strip(),
            username=user.get("username"),
            chat_title="Your Group",
        )
        kb = build_custom_keyboard(cfg["buttons"], chat_id=payload.chat_id, scope=f"cmd_{cfg['cmd_name']}")
        try:
            await bot.send_message(
                chat_id=int(user["id"]),
                text=body,
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        except TelegramForbiddenError:
            raise HTTPException(status_code=400, detail="Start the bot in DM first (/start) to preview.")
        return {"ok": True, "message": f"Preview for /{cfg['cmd_name']} sent to your DM!"}

    return api
