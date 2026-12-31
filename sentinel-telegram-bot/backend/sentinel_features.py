import asyncio
import hashlib
import hmac
import html
import json
import logging
import os
import re
import sqlite3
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
)
from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from sentinel_ui import (
    build_custom_keyboard,
    ce,
    emojify_html,
    is_in_log_forward,
    register_log_forwarder,
    resolve_command_alias,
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

VALID_STYLES = {"default", "primary", "success", "danger"}
VALID_BTN_TYPES = {"url", "popup", "message"}


# =========================================================
# PERSISTENT SQLITE STORE (Zero Extra Dependencies)
# =========================================================
class FeaturesStore:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_db(self) -> None:
        parent = os.path.dirname(self.db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with self._conn() as c:
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS sentinel_dm_greeter (
                    chat_id INTEGER PRIMARY KEY,
                    enabled_join_request INTEGER DEFAULT 0,
                    enabled_join INTEGER DEFAULT 0,
                    auto_approve INTEGER DEFAULT 0,
                    message_html TEXT DEFAULT '',
                    buttons_json TEXT DEFAULT '[]',
                    updated_at INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS sentinel_log_links (
                    chat_id INTEGER PRIMARY KEY,
                    enabled INTEGER DEFAULT 0,
                    log_chat_id INTEGER DEFAULT NULL,
                    log_chat_title TEXT DEFAULT '',
                    topic_id INTEGER DEFAULT NULL,
                    filters_json TEXT DEFAULT '{"moderation":true,"commands":true,"joins":true,"settings":true}',
                    updated_at INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS sentinel_changes_cfg (
                    chat_id INTEGER NOT NULL,
                    cmd_name TEXT NOT NULL,
                    message_html TEXT DEFAULT '',
                    buttons_json TEXT DEFAULT '[]',
                    enabled INTEGER DEFAULT 1,
                    updated_at INTEGER DEFAULT 0,
                    PRIMARY KEY (chat_id, cmd_name)
                );

                CREATE TABLE IF NOT EXISTS sentinel_known_chats (
                    chat_id INTEGER PRIMARY KEY,
                    title TEXT DEFAULT '',
                    chat_type TEXT DEFAULT 'supergroup',
                    is_forum INTEGER DEFAULT 0,
                    updated_at INTEGER DEFAULT 0
                );
                """
            )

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

    # --- Known Chats (for Log Group Dropdown) ---
    def upsert_chat(self, chat_id: int, title: str, chat_type: str = "supergroup", is_forum: bool = False) -> None:
        if chat_id >= 0:
            return
        with self._conn() as c:
            c.execute(
                """
                INSERT INTO sentinel_known_chats (chat_id, title, chat_type, is_forum, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    title=excluded.title,
                    chat_type=excluded.chat_type,
                    is_forum=excluded.is_forum,
                    updated_at=excluded.updated_at
                """,
                (chat_id, title or f"Group {chat_id}", chat_type, int(bool(is_forum)), int(time.time())),
            )

    def remove_chat(self, chat_id: int) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM sentinel_known_chats WHERE chat_id = ?", (chat_id,))

    def list_known_chats(self, exclude_chat_id: Optional[int] = None) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT chat_id, title, chat_type, is_forum FROM sentinel_known_chats ORDER BY updated_at DESC"
            ).fetchall()
        return [
            {
                "chat_id": int(r["chat_id"]),
                "title": r["title"],
                "chat_type": r["chat_type"],
                "is_forum": bool(r["is_forum"]),
            }
            for r in rows
            if exclude_chat_id is None or int(r["chat_id"]) != int(exclude_chat_id)
        ]

    # --- DM Greeter ---
    def get_dm_greeter(self, chat_id: int) -> dict[str, Any]:
        with self._conn() as c:
            r = c.execute("SELECT * FROM sentinel_dm_greeter WHERE chat_id = ?", (chat_id,)).fetchone()
        if not r:
            return {
                "enabled_join_request": False,
                "enabled_join": False,
                "auto_approve": False,
                "message_html": DEFAULT_DM_TEXT,
                "buttons": [],
            }
        try:
            btns = json.loads(r["buttons_json"] or "[]")
        except Exception:
            btns = []
        return {
            "enabled_join_request": bool(r["enabled_join_request"]),
            "enabled_join": bool(r["enabled_join"]),
            "auto_approve": bool(r["auto_approve"]),
            "message_html": r["message_html"] or DEFAULT_DM_TEXT,
            "buttons": btns,
        }

    def save_dm_greeter(self, chat_id: int, data: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_dm_greeter(chat_id)
        merged = {
            "enabled_join_request": bool(data.get("enabled_join_request", cur["enabled_join_request"])),
            "enabled_join": bool(data.get("enabled_join", cur["enabled_join"])),
            "auto_approve": bool(data.get("auto_approve", cur["auto_approve"])),
            "message_html": str(data.get("message_html", cur["message_html"])).strip() or DEFAULT_DM_TEXT,
            "buttons": self._clean_buttons(data["buttons"]) if "buttons" in data else cur["buttons"],
        }
        with self._conn() as c:
            c.execute(
                """
                INSERT INTO sentinel_dm_greeter
                    (chat_id, enabled_join_request, enabled_join, auto_approve, message_html, buttons_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    enabled_join_request=excluded.enabled_join_request,
                    enabled_join=excluded.enabled_join,
                    auto_approve=excluded.auto_approve,
                    message_html=excluded.message_html,
                    buttons_json=excluded.buttons_json,
                    updated_at=excluded.updated_at
                """,
                (
                    chat_id,
                    int(merged["enabled_join_request"]),
                    int(merged["enabled_join"]),
                    int(merged["auto_approve"]),
                    merged["message_html"],
                    json.dumps(merged["buttons"]),
                    int(time.time()),
                ),
            )
        return merged

    # --- Secondary Log Group ---
    def get_log_link(self, chat_id: int) -> dict[str, Any]:
        default_filters = {"moderation": True, "commands": True, "joins": True, "settings": True}
        with self._conn() as c:
            r = c.execute("SELECT * FROM sentinel_log_links WHERE chat_id = ?", (chat_id,)).fetchone()
        if not r:
            return {
                "enabled": False,
                "log_chat_id": None,
                "log_chat_title": "",
                "topic_id": None,
                "filters": default_filters,
            }
        try:
            flt = {**default_filters, **json.loads(r["filters_json"] or "{}")}
        except Exception:
            flt = default_filters
        return {
            "enabled": bool(r["enabled"]),
            "log_chat_id": int(r["log_chat_id"]) if r["log_chat_id"] is not None else None,
            "log_chat_title": r["log_chat_title"] or "",
            "topic_id": int(r["topic_id"]) if r["topic_id"] is not None else None,
            "filters": flt,
        }

    def save_log_link(self, chat_id: int, data: dict[str, Any]) -> dict[str, Any]:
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

        with self._conn() as c:
            c.execute(
                """
                INSERT INTO sentinel_log_links
                    (chat_id, enabled, log_chat_id, log_chat_title, topic_id, filters_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    enabled=excluded.enabled,
                    log_chat_id=excluded.log_chat_id,
                    log_chat_title=excluded.log_chat_title,
                    topic_id=excluded.topic_id,
                    filters_json=excluded.filters_json,
                    updated_at=excluded.updated_at
                """,
                (
                    chat_id,
                    int(enabled),
                    log_chat_id,
                    title,
                    topic_id,
                    json.dumps(filters),
                    int(time.time()),
                ),
            )
        return self.get_log_link(chat_id)

    def is_any_log_destination(self, chat_id: int) -> bool:
        with self._conn() as c:
            r = c.execute(
                "SELECT 1 FROM sentinel_log_links WHERE enabled = 1 AND log_chat_id = ? LIMIT 1",
                (chat_id,),
            ).fetchone()
        return r is not None

    # --- /changes Custom Messages & Buttons ---
    @staticmethod
    def _clean_cmd(cmd: str) -> str:
        return resolve_command_alias(cmd)

    def list_changes(self, chat_id: int) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM sentinel_changes_cfg WHERE chat_id = ? ORDER BY cmd_name ASC",
                (chat_id,),
            ).fetchall()
        saved = {}
        for r in rows:
            try:
                btns = json.loads(r["buttons_json"] or "[]")
            except Exception:
                btns = []
            saved[r["cmd_name"]] = {
                "cmd_name": r["cmd_name"],
                "message_html": r["message_html"] or "",
                "buttons": btns,
                "enabled": bool(r["enabled"]),
            }

        out = []
        seen = set()
        for cmd, desc in DEFAULT_CHANGES_COMMANDS:
            seen.add(cmd)
            item = saved.get(
                cmd,
                {"cmd_name": cmd, "message_html": "", "buttons": [], "enabled": True},
            )
            item["label"] = desc
            out.append(item)

        for cmd, item in saved.items():
            if cmd not in seen:
                item["label"] = f"Custom /{cmd}"
                out.append(item)
        return out

    def get_change(self, chat_id: int, cmd_name: str) -> dict[str, Any]:
        cmd = self._clean_cmd(cmd_name)
        with self._conn() as c:
            r = c.execute(
                "SELECT * FROM sentinel_changes_cfg WHERE chat_id = ? AND cmd_name = ?",
                (chat_id, cmd),
            ).fetchone()
        if not r:
            return {"cmd_name": cmd, "message_html": "", "buttons": [], "enabled": True}
        try:
            btns = json.loads(r["buttons_json"] or "[]")
        except Exception:
            btns = []
        return {
            "cmd_name": cmd,
            "message_html": r["message_html"] or "",
            "buttons": btns,
            "enabled": bool(r["enabled"]),
        }

    def save_change(self, chat_id: int, cmd_name: str, data: dict[str, Any]) -> dict[str, Any]:
        cmd = self._clean_cmd(cmd_name)
        if not cmd:
            raise ValueError("Invalid command name.")
        cur = self.get_change(chat_id, cmd)
        msg_html = str(data.get("message_html", cur["message_html"]))
        buttons = self._clean_buttons(data["buttons"]) if "buttons" in data else cur["buttons"]
        enabled = bool(data.get("enabled", cur["enabled"]))
        with self._conn() as c:
            c.execute(
                """
                INSERT INTO sentinel_changes_cfg (chat_id, cmd_name, message_html, buttons_json, enabled, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id, cmd_name) DO UPDATE SET
                    message_html=excluded.message_html,
                    buttons_json=excluded.buttons_json,
                    enabled=excluded.enabled,
                    updated_at=excluded.updated_at
                """,
                (chat_id, cmd, msg_html, json.dumps(buttons), int(enabled), int(time.time())),
            )
        return self.get_change(chat_id, cmd)

    def delete_change(self, chat_id: int, cmd_name: str) -> None:
        cmd = self._clean_cmd(cmd_name)
        with self._conn() as c:
            c.execute("DELETE FROM sentinel_changes_cfg WHERE chat_id = ? AND cmd_name = ?", (chat_id, cmd))


# =========================================================
# TEMPLATE RENDERING & SECONDARY LOG FORWARDING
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

    rendered = (template or DEFAULT_DM_TEXT)
    for k, v in (
        ("{mention}", mention),
        ("{first_name}", safe_first),
        ("{name}", safe_full),
        ("{user}", mention),
        ("{username}", handle),
        ("{chat}", safe_chat),
        ("{id}", str(user_id)),
    ):
        rendered = rendered.replace(k, v)
    return emojify_html(rendered, tier="prem")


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
        src_chat_id = getattr(method, "chat_id", None)
        if not isinstance(src_chat_id, int) or src_chat_id >= 0:
            return
        if store.is_any_log_destination(src_chat_id):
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
            # Fallback if main group restricts forwarding (protect_content)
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
    try:
        await bot.send_message(int(cfg["log_chat_id"]), text_html, **kwargs)
    except Exception as e:
        log.debug("Direct log send failed: %s", e)


# =========================================================
# BOT ROUTER: DM GREETER, cbtn:* BUTTONS & /changes BUILDER
# =========================================================
def _resolve_db_path(sentinel_db: Any) -> str:
    for attr in ("db_path", "path", "sqlite_path", "database_path"):
        val = getattr(sentinel_db, attr, None)
        if isinstance(val, str) and val.strip():
            return val
    return os.getenv("DATABASE_PATH") or os.getenv("DB_PATH") or "sentinel.db"


async def _is_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    owner_env = os.getenv("OWNER_ID") or os.getenv("BOT_OWNER_ID") or ""
    if owner_env.isdigit() and int(owner_env) == int(user_id):
        return True
    try:
        m = await bot.get_chat_member(chat_id, user_id)
        st = getattr(m.status, "value", str(m.status)).lower()
        return st in {"creator", "administrator"}
    except Exception:
        return False


def create_features_router(store: FeaturesStore) -> Router:
    router = Router(name="sentinel_features")
    # Clean lightweight editor session: (chat_id, user_id) -> {"mode": ..., "cmd": ..., "draft": ..., "exp": ts}
    pending_edit: dict[tuple[int, int], dict[str, Any]] = {}

    def _get_session(chat_id: int, user_id: int) -> Optional[dict[str, Any]]:
        s = pending_edit.get((chat_id, user_id))
        if not s:
            return None
        if s.get("exp", 0) < time.time():
            pending_edit.pop((chat_id, user_id), None)
            return None
        return s

    # --- Track groups where Sentinel is added/active for the Mini App Log Group picker ---
    @router.my_chat_member()
    async def on_bot_membership(event: ChatMemberUpdated):
        chat = event.chat
        if chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
            return
        new_st = getattr(event.new_chat_member.status, "value", str(event.new_chat_member.status)).lower()
        if new_st in {"left", "kicked"}:
            store.remove_chat(chat.id)
        else:
            store.upsert_chat(
                chat.id,
                chat.title or f"Group {chat.id}",
                str(chat.type.value if hasattr(chat.type, "value") else chat.type),
                bool(getattr(chat, "is_forum", False)),
            )

    # --- DM Greeter: Join Request (works even if user never started bot) ---
    @router.chat_join_request()
    async def on_join_request(req: ChatJoinRequest, bot: Bot):
        chat = req.chat
        user = req.from_user
        store.upsert_chat(chat.id, chat.title or f"Group {chat.id}", "supergroup", bool(getattr(chat, "is_forum", False)))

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

    # --- DM Greeter: Regular Group Join ---
    @router.chat_member()
    async def on_member_join(event: ChatMemberUpdated, bot: Bot):
        chat = event.chat
        if chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
            return
        old_st = getattr(event.old_chat_member.status, "value", str(event.old_chat_member.status)).lower()
        new_st = getattr(event.new_chat_member.status, "value", str(event.new_chat_member.status)).lower()
        if not (old_st in {"left", "kicked"} and new_st == "member"):
            return

        user = event.new_chat_member.user
        if user.is_bot:
            return

        cfg = store.get_dm_greeter(chat.id)
        if not cfg["enabled_join"]:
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
        try:
            await bot.send_message(
                chat_id=user.id,
                text=body,
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
                disable_web_page_preview=True,
            )
        except (TelegramForbiddenError, TelegramBadRequest):
            pass  # User has not started the bot in DM yet — silently ignore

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

    # --- Clean /changes Command & Inline Button/Color Builder ---
    def _changes_home_kb(chat_id: int) -> InlineKeyboardMarkup:
        items = store.list_changes(chat_id)
        rows = []
        row = []
        for it in items[:10]:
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
            return await msg.reply("Run <code>/changes</code> inside your group (or manage everything in the Mini App Studio).", parse_mode=ParseMode.HTML)
        store.upsert_chat(msg.chat.id, msg.chat.title or f"Group {msg.chat.id}", "supergroup", bool(getattr(msg.chat, "is_forum", False)))
        if not await _is_admin(bot, msg.chat.id, msg.from_user.id):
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
        if not await _is_admin(bot, chat_id, cb.from_user.id):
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
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[styled_button("Cancel", emoji="✖", callback_data=f"chui:open:{chat_id}:{target}")]]),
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
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[styled_button("Cancel", emoji="✖", callback_data=f"chui:open:{chat_id}:{target}")]]),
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
                store.save_dm_greeter(chat_id, {"buttons": btns})
            else:
                cfg = store.get_change(chat_id, target)
                btns = list(cfg["buttons"])
                draft["row"] = len(btns) // 2
                btns.append(draft)
                store.save_change(chat_id, target, {"buttons": btns})
            pending_edit.pop((chat_id, cb.from_user.id), None)
            card, kb = _changes_item_card(chat_id, target)
            await cb.message.edit_text(card, parse_mode=ParseMode.HTML, reply_markup=kb)
            return await cb.answer("Button added!")

        if action == "clrbtn":
            if target == "__dm__":
                store.save_dm_greeter(chat_id, {"buttons": []})
            else:
                store.save_change(chat_id, target, {"buttons": []})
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

    router.has_session = lambda cid, uid: bool(_get_session(cid, uid))

    @router.message(
        F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
        F.text,
        lambda m: bool(m.from_user and _get_session(m.chat.id, m.from_user.id)),
    )
    async def on_changes_input(msg: Message):
        if not msg.from_user or not msg.text:
            return
        # Passively record active group for the Mini App Log Group picker
        store.upsert_chat(msg.chat.id, msg.chat.title or f"Group {msg.chat.id}", "supergroup", bool(getattr(msg.chat, "is_forum", False)))

        sess = _get_session(msg.chat.id, msg.from_user.id)
        if not sess:
            return
        if msg.text.startswith("/"):
            return

        target = sess["target"]
        if sess["mode"] == "msg":
            raw_html = getattr(msg, "html_text", None) or html.escape(msg.text)
            if target == "__dm__":
                store.save_dm_greeter(msg.chat.id, {"message_html": raw_html})
            else:
                store.save_change(msg.chat.id, target, {"message_html": raw_html})
            pending_edit.pop((msg.chat.id, msg.from_user.id), None)
            card, kb = _changes_item_card(msg.chat.id, target)
            await msg.reply(card, parse_mode=ParseMode.HTML, reply_markup=kb)
            return

        if sess["mode"] == "btn_spec":
            if "|" not in msg.text:
                return await msg.reply("Use format: <code>Label | https://link.com</code> or <code>Label | Popup message</code>", parse_mode=ParseMode.HTML)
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


def create_features_api_router(store: FeaturesStore, bot: Bot) -> APIRouter:
    api = APIRouter(prefix="/api/miniapp/studio", tags=["sentinel-studio"])

    async def _require_admin(chat_id: int, init_data: str) -> dict[str, Any]:
        user = _verify_init_data(init_data, bot.token)
        uid = int(user.get("id", 0))
        if not uid or not await _is_admin(bot, chat_id, uid):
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
        saved = store.save_dm_greeter(payload.chat_id, patch)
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
            saved = store.save_log_link(
                payload.chat_id,
                {"enabled": False, "log_chat_id": None, "log_chat_title": "", "topic_id": None},
            )
            return {"log_group": saved}

        patch = payload.model_dump(exclude_none=True, exclude={"chat_id", "unlink"})
        if payload.log_chat_id is not None:
            try:
                dest = await bot.get_chat(int(payload.log_chat_id))
                patch["log_chat_title"] = dest.title or f"Group {dest.id}"
                store.upsert_chat(dest.id, patch["log_chat_title"], "supergroup", bool(getattr(dest, "is_forum", False)))
            except Exception as e:
                raise HTTPException(
                    status_code=400,
                    detail=f"Bot cannot reach group {payload.log_chat_id}. Add Sentinel there as admin first. ({e})",
                )
        try:
            saved = store.save_log_link(payload.chat_id, patch)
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
        try:
            await bot.send_message(int(cfg["log_chat_id"]), text, **kwargs)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Could not post to log group: {e}")
        return {"ok": True, "message": "Test log posted to secondary group!"}

    @api.post("/changes")
    async def update_change_cmd(
        payload: ChangeCmdPayload,
        x_telegram_init_data: str = Header(default=""),
    ):
        await _require_admin(payload.chat_id, x_telegram_init_data)
        if payload.delete:
            store.delete_change(payload.chat_id, payload.cmd_name)
            return {"changes": store.list_changes(payload.chat_id)}
        patch = payload.model_dump(exclude_none=True, exclude={"chat_id", "cmd_name", "delete"})
        if "buttons" in patch:
            patch["buttons"] = [b.model_dump() for b in payload.buttons or []]
        try:
            store.save_change(payload.chat_id, payload.cmd_name, patch)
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


# =========================================================
# ONE-LINE BOOTSTRAP HOOK FOR backend/main.py
# =========================================================
def attach_sentinel_features(app: Any, dp: Any, bot: Bot, sentinel_db: Any) -> FeaturesStore:
    """Wire DM Greeter, /changes builder, Secondary Log forwarder, and Studio APIs."""
    store = FeaturesStore(_resolve_db_path(sentinel_db))
    register_log_forwarder(_make_log_forwarder(store))
    dp.include_router(create_features_router(store))
    app.include_router(create_features_api_router(store, bot))
    log.info("Sentinel Features mounted (DM Greeter, /changes Button Builder, Secondary Log Group).")
    return store
