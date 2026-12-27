import asyncio
import html
import os
import re
import shlex
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ReactionTypeCustomEmoji,
    ReactionTypeEmoji,
)
from sentinel_db import SentinelDB, calc_level


def _parse_id_set(env_name: str) -> set[int]:
    raw = os.getenv(env_name, "")
    return {int(x.strip()) for x in raw.split(",") if x.strip().lstrip("-").isdigit()}


def _parse_duration(token: str) -> Optional[timedelta]:
    m = re.fullmatch(r"(\d+)([smhd])", token.lower())
    if not m:
        return None
    val = int(m.group(1))
    unit = m.group(2)
    return {"s": timedelta(seconds=val), "m": timedelta(minutes=val), "h": timedelta(hours=val), "d": timedelta(days=val)}[unit]


def _utf16_slice(text: str, offset: int, length: int) -> str:
    raw = text.encode("utf-16-le")
    return raw[offset * 2 : (offset + length) * 2].decode("utf-16-le", errors="ignore")


def _extract_reaction_from_msg(message: Message, inline_plain: Optional[str] = None) -> tuple[str, str]:
    """
    Returns (standard_emoji, custom_emoji_id).
    Supports both Telegram Premium custom emojis and standard Unicode emojis.
    """
    text = message.text or ""
    entities = message.entities or []

    if inline_plain is None:
        for ent in entities:
            if ent.type == "custom_emoji" and ent.custom_emoji_id:
                fallback = _utf16_slice(text, ent.offset, ent.length).strip() or "⭐"
                return fallback, str(ent.custom_emoji_id)
        stripped = text.strip()
        if stripped and not re.search(r"[A-Za-z0-9]", stripped) and len(stripped) <= 10:
            return stripped, ""
        return "", ""

    cmd_end = text.lower().find(inline_plain.lower())
    for ent in entities:
        if ent.type == "custom_emoji" and ent.custom_emoji_id:
            piece = _utf16_slice(text, ent.offset, ent.length).strip()
            if piece and inline_plain.strip() == piece:
                return piece, str(ent.custom_emoji_id)
            if cmd_end != -1 and len(inline_plain.strip()) <= 4:
                return piece or "⭐", str(ent.custom_emoji_id)

    cand = inline_plain.strip()
    if cand and not re.search(r"[A-Za-z0-9]", cand) and len(cand) <= 10:
        return cand, ""
    return "", ""


_SMALL_CAPS = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢ",
)


def _sc(text: str) -> str:
    return text.translate(_SMALL_CAPS)


_ID_TIMELINE = [
    (100_000_000, "2013 – 2015"),
    (250_000_000, "2015 – 2016"),
    (450_000_000, "2017"),
    (750_000_000, "2018"),
    (1_050_000_000, "2019"),
    (1_550_000_000, "2020"),
    (2_200_000_000, "2021"),
    (5_600_000_000, "2022"),
    (6_500_000_000, "2023"),
    (7_500_000_000, "2024"),
    (8_300_000_000, "2025"),
]


def _estimate_account_age(user_id: int) -> str:
    for threshold, label in _ID_TIMELINE:
        if user_id < threshold:
            return f"~{label}"
    return "~2026"


CMD_META: list[tuple[str, str, str]] = [
    ("ban", "🔨", "Ban"),
    ("unban", "✅", "Unban"),
    ("kick", "👢", "Kick"),
    ("mute", "🔇", "Mute"),
    ("unmute", "🔊", "Unmute"),
    ("warn", "⚠️", "Warn"),
    ("resetwarns", "♻️", "ResetWarns"),
    ("fban", "🌐", "Fban"),
    ("unfban", "🔓", "Unfban"),
    ("del", "🗑", "Del"),
    ("purge", "🧹", "Purge"),
]
CMD_META_MAP = {k: (icon, label) for k, icon, label in CMD_META}
EDITABLE_CMDS = set(CMD_META_MAP.keys())

DEFAULT_REPLIES: dict[str, str] = {
    "ban": "🔨 <b>Banned</b> {user}",
    "unban": "✅ <b>Unbanned</b> {user}",
    "kick": "👢 <b>Kicked</b> {user}",
    "mute": "🔇 <b>Muted</b> {user} {duration}",
    "unmute": "🔊 <b>Unmuted</b> {user}",
    "warn": "⚠️ <b>Warned</b> {user} ({warns}/{limit})",
    "resetwarns": "✅ <b>Cleared warnings</b> for {user}",
    "fban": "🌐 <b>Federated Ban Applied</b>\nUser: {user} (<code>{id}</code>)",
    "unfban": "✅ Removed {user} (<code>{id}</code>) from federation ban list.",
    "del": "🗑 <b>Deleted message</b> from {user}",
    "purge": "🧹 <b>Purge complete.</b>",
}

DEFAULT_INFO_EMOJIS: dict[str, str] = {
    "header": "🧬",
    "id": "🆔",
    "user": "👤",
    "tag": "🔗",
    "premium": "⭐",
    "age": "📅",
    "role": "👑",
    "stats": "📊",
    "rep": "⚡",
    "shield": "🛡",
    "bio": "📝",
}

UNMUTE_PERMS = ChatPermissions(
    can_send_messages=True,
    can_send_audios=True,
    can_send_documents=True,
    can_send_photos=True,
    can_send_videos=True,
    can_send_video_notes=True,
    can_send_voice_notes=True,
    can_send_polls=True,
    can_send_other_messages=True,
    can_add_web_page_previews=True,
)


def _mention(user_id: Optional[int], name: str) -> str:
    safe = html.escape(name or "Member")
    if user_id:
        return f'<a href="tg://user?id={user_id}"><b>{safe}</b></a>'
    return f"<b>{safe}</b>"


class SentinelRoseHandlers:
    def __init__(self, db: SentinelDB):
        self.db = db
        self.router = Router(name="sentinel_rose")
        self.owner_ids = _parse_id_set("OWNER_ID") | _parse_id_set("AUTHORIZED_IDS")
        # Unified capture session per (chat_id, admin_id) for /change, Word Reactions & Blacklist
        self._pending_input: dict[tuple[int, int], dict[str, Any]] = {}
        self._register()

    # ---------- PERMISSION CHECKS ----------
    async def is_owner(self, bot: Bot, chat_id: int, user_id: int) -> bool:
        if user_id in self.owner_ids:
            return True
        try:
            member = await bot.get_chat_member(chat_id, user_id)
            return member.status == ChatMemberStatus.CREATOR
        except Exception:
            return False

    async def is_approved_admin(self, bot: Bot, chat_id: int, user_id: int) -> bool:
        if await self.is_owner(bot, chat_id, user_id):
            return True
        return await self.db.is_rose_admin(chat_id, user_id)

    async def is_tg_admin(self, bot: Bot, chat_id: int, user_id: int) -> bool:
        if user_id in self.owner_ids:
            return True
        try:
            member = await bot.get_chat_member(chat_id, user_id)
            return member.status in (ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR)
        except Exception:
            return False

    async def _extract_target(self, message: Message) -> tuple[Optional[int], str, str]:
        raw = (message.text or "").strip()
        parts = raw.split(maxsplit=1)
        rest = parts[1].strip() if len(parts) > 1 else ""

        if message.reply_to_message and message.reply_to_message.from_user:
            u = message.reply_to_message.from_user
            return u.id, u.full_name, rest

        for ent in (message.entities or []):
            if ent.type == "text_mention" and ent.user:
                after = raw[ent.offset + ent.length :].strip()
                return ent.user.id, ent.user.full_name, after

        if rest:
            first, *tail = rest.split(maxsplit=1)
            trailing = tail[0].strip() if tail else ""
            if first.isdigit():
                return int(first), f"User {first}", trailing
            if first.startswith("@") and len(first) > 1:
                found = await self.db.find_user_by_username(message.chat.id, first)
                if found:
                    return int(found["user_id"]), found["display_name"] or first, trailing

        return None, "", rest

    async def _resolve_info_target(self, message: Message, bot: Bot) -> tuple[Optional[int], Any, Optional[str]]:
        raw = (message.text or "").strip()
        parts = raw.split(maxsplit=1)
        arg = parts[1].strip().split()[0] if len(parts) > 1 and parts[1].strip() else ""

        for ent in (message.entities or []):
            if ent.type == "text_mention" and ent.user:
                return ent.user.id, ent.user, None

        if arg:
            if arg.lstrip("-").isdigit():
                return int(arg), None, None

            if arg.startswith("@") and len(arg) > 1:
                found = await self.db.find_user_by_username(message.chat.id, arg)
                if found:
                    return int(found["user_id"]), None, None
                try:
                    c = await bot.get_chat(arg)
                    return int(c.id), None, None
                except Exception:
                    return None, None, (
                        f"❌ Couldn't look up <code>{html.escape(arg)}</code> because they haven't interacted in any Sentinel group yet.\n"
                        "<b>How to inspect users outside this group:</b>\n"
                        "• Pass their numeric ID: <code>/info 123456789</code>\n"
                        "• Or <b>forward</b> any message from them here and reply <code>/info</code>"
                    )

            return None, None, "Usage: <code>/info</code>, reply <code>/info</code>, <code>/info @username</code>, or <code>/info &lt;user_id&gt;</code>"

        if message.reply_to_message:
            rep = message.reply_to_message
            f_origin = getattr(rep, "forward_origin", None)
            if f_origin is not None:
                sender_user = getattr(f_origin, "sender_user", None)
                if sender_user is not None:
                    return sender_user.id, sender_user, None
                hidden_name = getattr(f_origin, "sender_user_name", None)
                if hidden_name:
                    return None, None, (
                        f"🔒 <b>{html.escape(hidden_name)}</b> has Forward Privacy enabled, so Telegram hides their User ID.\n"
                        "Pass their numeric ID directly with <code>/info &lt;user_id&gt;</code> instead."
                    )
            if rep.from_user:
                return rep.from_user.id, rep.from_user, None

        if message.from_user:
            return message.from_user.id, message.from_user, None
        return None, None, "Could not determine user."

    # ---------- SHARED STUDIO HELPERS ----------
    async def _safe_edit_panel(
        self, bot: Bot, chat_id: int, msg_id: int, text: str, kb: InlineKeyboardMarkup
    ) -> None:
        try:
            await bot.edit_message_text(
                chat_id=chat_id, message_id=msg_id, text=text,
                parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True,
            )
        except Exception:
            try:
                await bot.send_message(
                    chat_id, text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True
                )
            except Exception:
                pass

    def _clean_trigger(self, raw: str) -> str:
        trig = raw.strip().strip('"').strip("'").lower()
        encoded = trig.encode("utf-8")[:32]
        return encoded.decode("utf-8", errors="ignore").strip()

    async def _flash_hint(self, message: Message, text: str) -> None:
        hint = await message.reply(text, parse_mode="HTML")

        async def _del(m: Message):
            await asyncio.sleep(4)
            try:
                await m.delete()
            except Exception:
                pass

        asyncio.create_task(_del(hint))

    # ---------- UNIFIED /change STUDIO VIEWS ----------
    async def _build_change_home(self, chat_id: int) -> tuple[str, InlineKeyboardMarkup]:
        saved_rows = await self.db.list_custom_replies(chat_id)
        customized = {r["cmd_name"] for r in saved_rows if r.get("text_html") or r.get("sticker_id")}
        word_reacts = await self.db.list_filters(chat_id)
        bl_words = await self.db.list_blacklist_words(chat_id)

        kb_rows: list[list[InlineKeyboardButton]] = []
        buf: list[InlineKeyboardButton] = []
        for cmd, icon, label in CMD_META:
            dot = "●" if cmd in customized else "○"
            buf.append(InlineKeyboardButton(text=f"{dot} {icon} {label}", callback_data=f"schange:cmd:{cmd}"))
            if len(buf) == 3:
                kb_rows.append(buf)
                buf = []
        if buf:
            kb_rows.append(buf)

        # Integrated Word Reactions + Blacklist studio buttons
        kb_rows.append([
            InlineKeyboardButton(text=f"⚡ Word Reactions ({len(word_reacts)})", callback_data="sreact:home"),
            InlineKeyboardButton(text=f"🚫 Word Blacklist ({len(bl_words)})", callback_data="sbl:home"),
        ])
        kb_rows.append([InlineKeyboardButton(text="✖️ Close", callback_data="schange:close")])

        text = (
            f"🎨 <b>{_sc('SENTINEL REACTION STUDIO')}</b>\n"
            f"<blockquote>"
            f"Customize moderation replies, <b>word-triggered reactions</b> (e.g. <code>soon</code>), and the <b>word blacklist</b> from one menu.\n\n"
            f"• <b>●</b> Custom Commands: <b>{len(customized)}/{len(CMD_META)}</b>\n"
            f"• <b>⚡</b> Word Reactions: <b>{len(word_reacts)}</b>   •   <b>🚫</b> Blocked Words: <b>{len(bl_words)}</b>"
            f"</blockquote>"
        )
        return text, InlineKeyboardMarkup(inline_keyboard=kb_rows)

    async def _build_change_cmd_view(
        self, chat_id: int, cmd: str, notice: str = ""
    ) -> tuple[str, InlineKeyboardMarkup]:
        icon, _ = CMD_META_MAP[cmd]
        custom = await self.db.get_custom_reply(chat_id, cmd)
        text_html = (custom.get("text_html") or "").strip() if custom else ""
        sticker_id = (custom.get("sticker_id") or "").strip() if custom else ""
        is_custom = bool(text_html or sticker_id)

        if text_html:
            reply_preview = text_html
            text_state = "Custom"
        elif sticker_id:
            reply_preview = "<i>(Sticker only — no text unless a reason is given)</i>"
            text_state = "None"
        else:
            reply_preview = DEFAULT_REPLIES.get(cmd, "✅ Done.")
            text_state = "Default"

        sticker_state = "✅ Attached" if sticker_id else "None"
        header_notice = f"✨ <i>{html.escape(notice)}</i>\n\n" if notice else ""
        text = (
            f"{header_notice}"
            f"{icon} <b>{_sc(f'EDIT /{cmd.upper()} REACTION')}</b>\n"
            f"<blockquote>"
            f"<b>{_sc('Text')}:</b> {text_state}\n"
            f"{reply_preview}\n\n"
            f"<b>{_sc('Sticker')}:</b> {sticker_state}"
            f"</blockquote>\n"
            f"<blockquote>"
            f"<b>{_sc('Variables')}:</b> <code>{{user}}</code> <code>{{admin}}</code> <code>{{reason}}</code> "
            f"<code>{{duration}}</code> <code>{{warns}}</code> <code>{{limit}}</code> <code>{{chat}}</code>\n"
            f"<i>Any reason typed after /{cmd} auto-appends if {{reason}} isn't placed manually.</i>"
            f"</blockquote>"
        )

        rows: list[list[InlineKeyboardButton]] = [
            [
                InlineKeyboardButton(text="✏️ Set Text / Emoji", callback_data=f"schange:settext:{cmd}"),
                InlineKeyboardButton(text="🎭 Set Sticker", callback_data=f"schange:setsticker:{cmd}"),
            ],
            [
                InlineKeyboardButton(text="👁 Live Preview", callback_data=f"schange:preview:{cmd}"),
            ],
        ]

        cleanup_row: list[InlineKeyboardButton] = []
        if sticker_id:
            cleanup_row.append(InlineKeyboardButton(text="🚫 Clear Sticker", callback_data=f"schange:clrsticker:{cmd}"))
        if text_html and sticker_id:
            cleanup_row.append(InlineKeyboardButton(text="🚫 Sticker-Only", callback_data=f"schange:clrtext:{cmd}"))
        if is_custom:
            cleanup_row.append(InlineKeyboardButton(text="♻️ Reset Default", callback_data=f"schange:reset:{cmd}"))
        if cleanup_row:
            rows.append(cleanup_row)

        rows.append([
            InlineKeyboardButton(text="⬅️ Back to /change", callback_data="schange:home"),
            InlineKeyboardButton(text="✖️ Close", callback_data="schange:close"),
        ])
        return text, InlineKeyboardMarkup(inline_keyboard=rows)

    # ---------- WORD REACTION STUDIO (INSIDE /change & /react) ----------
    async def _build_react_home(self, chat_id: int, notice: str = "") -> tuple[str, InlineKeyboardMarkup]:
        rows = await self.db.list_filters(chat_id)
        kb_rows: list[list[InlineKeyboardButton]] = []
        buf: list[InlineKeyboardButton] = []

        for flt in rows[:20]:
            trig = flt["trigger_word"]
            if len(trig.encode("utf-8")) > 36:
                continue
            badges = ""
            if flt.get("react_emoji") or flt.get("react_custom_id"):
                badges += flt.get("react_emoji") or "⭐"
            if flt.get("reply_text"):
                badges += "💬"
            if flt.get("sticker_id"):
                badges += "🎭"
            label = f"{badges or '•'} {trig[:16]}"
            buf.append(InlineKeyboardButton(text=label, callback_data=f"sreact:ed:{trig}"))
            if len(buf) == 2:
                kb_rows.append(buf)
                buf = []
        if buf:
            kb_rows.append(buf)

        kb_rows.append([InlineKeyboardButton(text="➕ Add Trigger Word", callback_data="sreact:new")])
        kb_rows.append([
            InlineKeyboardButton(text="⬅️ Back to /change", callback_data="schange:home"),
            InlineKeyboardButton(text="✖️ Close", callback_data="sreact:close"),
        ])

        top_notice = f"✨ <i>{html.escape(notice)}</i>\n\n" if notice else ""
        text = (
            f"{top_notice}"
            f"⚡ <b>{_sc('WORD REACTION STUDIO')}</b>\n"
            f"<blockquote>"
            f"Automatically react to any message containing a trigger word (like <code>soon</code>) with an "
            f"<b>emoji reaction</b>, <b>custom text / Premium emoji reply</b>, or <b>sticker</b>.\n\n"
            f"• Active triggers: <b>{len(rows)}</b>\n"
            f"• Tap a word below to edit, or tap <b>➕ Add Trigger Word</b>."
            f"</blockquote>"
        )
        return text, InlineKeyboardMarkup(inline_keyboard=kb_rows)

    async def _build_react_item_view(
        self, chat_id: int, trig: str, notice: str = ""
    ) -> tuple[str, InlineKeyboardMarkup]:
        flt = await self.db.get_filter(chat_id, trig) or {}
        reply_text = (flt.get("reply_text") or "").strip()
        sticker_id = (flt.get("sticker_id") or "").strip()
        react_emoji = (flt.get("react_emoji") or "").strip()
        react_custom = (flt.get("react_custom_id") or "").strip()
        react_big = bool(flt.get("react_big", False))

        if react_custom:
            emoji_display = f'<tg-emoji emoji-id="{html.escape(react_custom)}">{html.escape(react_emoji or "⭐")}</tg-emoji> (Premium)'
        elif react_emoji:
            emoji_display = html.escape(react_emoji)
        else:
            emoji_display = "<i>None</i>"

        reply_display = reply_text if reply_text else "<i>None</i>"
        sticker_display = "✅ Attached" if sticker_id else "<i>None</i>"
        big_lbl = "ON" if react_big else "OFF"

        top_notice = f"✨ <i>{html.escape(notice)}</i>\n\n" if notice else ""
        text = (
            f"{top_notice}"
            f"⚡ <b>{_sc('TRIGGER')}:</b> <code>{html.escape(trig)}</code>\n"
            f"<blockquote>"
            f"<b>{_sc('Message Emoji React')}:</b> {emoji_display}"
            + (f"  •  Big Anim: <b>{big_lbl}</b>" if (react_emoji or react_custom) else "") + "\n"
            f"<b>{_sc('Reply Text')}:</b> {reply_display}\n"
            f"<b>{_sc('Sticker Reply')}:</b> {sticker_display}"
            f"</blockquote>\n"
            f"<blockquote>"
            f"<b>{_sc('Placeholders')}:</b> <code>{{user}}</code> <code>{{name}}</code> <code>{{chat}}</code>"
            f"</blockquote>"
        )

        rows: list[list[InlineKeyboardButton]] = [
            [
                InlineKeyboardButton(text="😀 Set Emoji React", callback_data=f"sreact:em:{trig}"),
                InlineKeyboardButton(text="✏️ Set Reply Text", callback_data=f"sreact:tx:{trig}"),
            ],
            [
                InlineKeyboardButton(text="🎭 Set Sticker", callback_data=f"sreact:st:{trig}"),
                InlineKeyboardButton(text=f"✨ Big Anim: {big_lbl}", callback_data=f"sreact:bg:{trig}"),
            ],
        ]

        clr_row: list[InlineKeyboardButton] = []
        if react_emoji or react_custom:
            clr_row.append(InlineKeyboardButton(text="🚫 Clear Emoji", callback_data=f"sreact:ce:{trig}"))
        if reply_text:
            clr_row.append(InlineKeyboardButton(text="🚫 Clear Text", callback_data=f"sreact:ct:{trig}"))
        if sticker_id:
            clr_row.append(InlineKeyboardButton(text="🚫 Clear Sticker", callback_data=f"sreact:cs:{trig}"))
        if clr_row:
            rows.append(clr_row)

        if flt:
            rows.append([InlineKeyboardButton(text="🗑 Delete Trigger", callback_data=f"sreact:dl:{trig}")])

        rows.append([
            InlineKeyboardButton(text="⬅️ Word Reactions", callback_data="sreact:home"),
            InlineKeyboardButton(text="🏠 /change", callback_data="schange:home"),
        ])
        return text, InlineKeyboardMarkup(inline_keyboard=rows)

    # ---------- WORD BLACKLIST STUDIO (INSIDE /change & /blacklist) ----------
    async def _build_blacklist_home(self, chat_id: int, notice: str = "") -> tuple[str, InlineKeyboardMarkup]:
        words = await self.db.list_blacklist_words(chat_id)
        st = await self.db.get_chat_settings(chat_id)
        mode = st.get("blacklist_mode", "delete")

        kb_rows: list[list[InlineKeyboardButton]] = []
        # Punishment mode switcher row
        mode_row = []
        for m_key, m_lbl in (("delete", "Delete"), ("warn", "Warn"), ("mute", "Mute"), ("ban", "Ban")):
            prefix = "✓ " if m_key == mode else ""
            mode_row.append(InlineKeyboardButton(text=f"{prefix}{m_lbl}", callback_data=f"sbl:mode:{m_key}"))
        kb_rows.append(mode_row)

        # Removable word pills (up to 18 displayed as tap-to-remove buttons)
        buf: list[InlineKeyboardButton] = []
        for w in words[:18]:
            if len(w.encode("utf-8")) <= 36:
                buf.append(InlineKeyboardButton(text=f"✕ {w[:18]}", callback_data=f"sbl:rm:{w}"))
                if len(buf) == 2:
                    kb_rows.append(buf)
                    buf = []
        if buf:
            kb_rows.append(buf)

        kb_rows.append([InlineKeyboardButton(text="➕ Add Blocked Word", callback_data="sbl:add")])
        kb_rows.append([
            InlineKeyboardButton(text="⬅️ Back to /change", callback_data="schange:home"),
            InlineKeyboardButton(text="✖️ Close", callback_data="sbl:close"),
        ])

        listed = ", ".join(f"<code>{html.escape(w)}</code>" for w in words[:40]) if words else "<i>None yet</i>"
        top_notice = f"✨ <i>{html.escape(notice)}</i>\n\n" if notice else ""
        text = (
            f"{top_notice}"
            f"🚫 <b>{_sc('WORD BLACKLIST STUDIO')}</b>\n"
            f"<blockquote>"
            f"<b>{_sc('Action Mode')}:</b> <b>{mode.upper()}</b>\n"
            f"<b>{_sc('Blocked Words')} ({len(words)}):</b> {listed}\n\n"
            f"<i>Tap a mode above to switch punishment, tap any ✕ word to unblock, or tap ➕ Add Blocked Word.</i>"
            f"</blockquote>"
        )
        return text, InlineKeyboardMarkup(inline_keyboard=kb_rows)

    # ---------- UNIFIED CAPTURE SESSION HANDLER ----------
    async def _handle_pending_input(
        self, message: Message, bot: Bot, pending_key: tuple[int, int], pending: dict[str, Any]
    ) -> bool:
        chat_id, uid = pending_key
        kind = pending["kind"]
        mode = pending["mode"]
        target = pending.get("target", "")
        panel_id = pending["panel_msg_id"]
        plain = (message.text or "").strip()

        # Exit cleanly on /cancel or any new slash command
        if plain.startswith("/"):
            self._pending_input.pop(pending_key, None)
            if plain.lower().startswith("/cancel"):
                try:
                    await message.delete()
                except Exception:
                    pass
                if kind == "change":
                    text, kb = await self._build_change_cmd_view(chat_id, target, notice="Edit cancelled.")
                elif kind == "react":
                    text, kb = (
                        await self._build_react_item_view(chat_id, target, notice="Cancelled.")
                        if target
                        else await self._build_react_home(chat_id, notice="Cancelled.")
                    )
                else:
                    text, kb = await self._build_blacklist_home(chat_id, notice="Cancelled.")
                await self._safe_edit_panel(bot, chat_id, panel_id, text, kb)
                return True
            return False

        # --- KIND 1: /change Moderation Command Reply ---
        if kind == "change":
            if message.sticker:
                await self.db.set_custom_reply(
                    chat_id, target, text_html=None, sticker_id=message.sticker.file_id, updated_by=uid
                )
                self._pending_input.pop(pending_key, None)
                try:
                    await message.delete()
                except Exception:
                    pass
                text, kb = await self._build_change_cmd_view(chat_id, target, notice="Sticker attached!")
                await self._safe_edit_panel(bot, chat_id, panel_id, text, kb)
                return True

            if message.html_text:
                await self.db.set_custom_reply(
                    chat_id, target, text_html=message.html_text.strip(), sticker_id=None, updated_by=uid
                )
                self._pending_input.pop(pending_key, None)
                try:
                    await message.delete()
                except Exception:
                    pass
                text, kb = await self._build_change_cmd_view(chat_id, target, notice="Custom reply saved!")
                await self._safe_edit_panel(bot, chat_id, panel_id, text, kb)
                return True

            await self._flash_hint(
                message,
                "Send a <b>sticker</b> (static, animated, or Premium), or tap Cancel."
                if mode == "sticker"
                else "Send a <b>text message</b> (emojis & formatting supported), or tap Cancel.",
            )
            return True

        # --- KIND 2: Word Reactions ---
        if kind == "react":
            if mode == "new_trigger":
                if not plain:
                    return True
                new_trig = self._clean_trigger(plain)
                self._pending_input.pop(pending_key, None)
                try:
                    await message.delete()
                except Exception:
                    pass
                if not new_trig:
                    text, kb = await self._build_react_home(chat_id, notice="Invalid trigger word.")
                else:
                    text, kb = await self._build_react_item_view(
                        chat_id, new_trig, notice=f"Configuring '{new_trig}' — pick emoji, text, or sticker below!"
                    )
                await self._safe_edit_panel(bot, chat_id, panel_id, text, kb)
                return True

            if mode == "emoji":
                std_e, cust_id = _extract_reaction_from_msg(message)
                if not std_e and not cust_id:
                    await self._flash_hint(message, "Send a single <b>emoji</b> (standard or Premium), or tap Cancel.")
                    return True
                await self.db.upsert_filter(
                    chat_id, target, react_emoji=std_e, react_custom_id=cust_id, added_by=uid
                )
                self._pending_input.pop(pending_key, None)
                try:
                    await message.delete()
                except Exception:
                    pass
                text, kb = await self._build_react_item_view(chat_id, target, notice="Emoji reaction saved!")
                await self._safe_edit_panel(bot, chat_id, panel_id, text, kb)
                return True

            if mode == "sticker":
                if not message.sticker:
                    await self._flash_hint(message, "Send any <b>sticker</b> (static, animated, or Premium), or tap Cancel.")
                    return True
                await self.db.upsert_filter(chat_id, target, sticker_id=message.sticker.file_id, added_by=uid)
                self._pending_input.pop(pending_key, None)
                try:
                    await message.delete()
                except Exception:
                    pass
                text, kb = await self._build_react_item_view(chat_id, target, notice="Sticker attached!")
                await self._safe_edit_panel(bot, chat_id, panel_id, text, kb)
                return True

            if mode == "text":
                if not message.html_text:
                    return True
                await self.db.upsert_filter(chat_id, target, reply_text=message.html_text.strip(), added_by=uid)
                self._pending_input.pop(pending_key, None)
                try:
                    await message.delete()
                except Exception:
                    pass
                text, kb = await self._build_react_item_view(chat_id, target, notice="Reply text saved!")
                await self._safe_edit_panel(bot, chat_id, panel_id, text, kb)
                return True

        # --- KIND 3: Word Blacklist ---
        if kind == "bl" and mode == "add_word":
            if not plain:
                return True
            added_words = [w.strip().lower() for w in plain.split(",") if w.strip()]
            for w in added_words:
                await self.db.add_blacklist_word(chat_id, w, uid)
            self._pending_input.pop(pending_key, None)
            try:
                await message.delete()
            except Exception:
                pass
            notice = f"Blocked {len(added_words)} word(s)." if len(added_words) > 1 else f"Blocked '{added_words[0]}'."
            text, kb = await self._build_blacklist_home(chat_id, notice=notice)
            await self._safe_edit_panel(bot, chat_id, panel_id, text, kb)
            return True

        return False

    # ---------- CUSTOM REPLY ENGINE (/change) ----------
    def _format_custom_template(
        self,
        template: str,
        *,
        target_id: Optional[int] = None,
        target_name: str = "",
        admin_id: Optional[int] = None,
        admin_name: str = "",
        reason: str = "",
        duration: str = "",
        warns: int = 0,
        limit: int = 3,
        chat_title: str = "",
    ) -> str:
        safe_reason = html.escape(reason.strip()) if reason and reason.strip() else ""
        has_reason_var = "{reason}" in template

        if not safe_reason and has_reason_var:
            lines = template.splitlines()
            cleaned_lines = []
            for line in lines:
                if "{reason}" in line:
                    stripped = re.sub(r"(?i)(reason\s*[:\-–—]?\s*)?\{reason\}", "", line).strip(" -:|")
                    if stripped:
                        cleaned_lines.append(stripped)
                else:
                    cleaned_lines.append(line)
            template = "\n".join(cleaned_lines)

        replacements = {
            "{user}": _mention(target_id, target_name),
            "{name}": html.escape(target_name or "Member"),
            "{id}": str(target_id or ""),
            "{admin}": _mention(admin_id, admin_name),
            "{reason}": safe_reason,
            "{duration}": html.escape(duration or ""),
            "{warns}": str(warns),
            "{limit}": str(limit),
            "{chat}": html.escape(chat_title or "Group"),
        }
        rendered = template
        for k, v in replacements.items():
            rendered = rendered.replace(k, v)

        rendered = re.sub(r"[ \t]{2,}", " ", rendered).strip()

        if safe_reason and not has_reason_var:
            rendered = f"{rendered}\n📝 <b>Reason:</b> {safe_reason}" if rendered else f"📝 <b>Reason:</b> {safe_reason}"

        return rendered

    async def _send_action_reply(
        self,
        bot: Bot,
        message: Message,
        cmd_name: str,
        *,
        target_id: Optional[int] = None,
        target_name: str = "",
        reason: str = "",
        duration: str = "",
        warns: int = 0,
        limit: int = 3,
        reply_to_msg: bool = True,
        auto_delete_sec: int = 0,
        preview_prefix: str = "",
    ) -> None:
        custom = await self.db.get_custom_reply(message.chat.id, cmd_name)
        sticker_id = (custom.get("sticker_id") or "").strip() if custom else ""
        raw_tpl = (custom.get("text_html") or "").strip() if custom else ""

        if not raw_tpl and not sticker_id:
            raw_tpl = DEFAULT_REPLIES.get(cmd_name, "✅ Done.")

        admin_id = message.from_user.id if message.from_user else None
        admin_name = message.from_user.full_name if message.from_user else "Admin"

        text_out = ""
        if raw_tpl:
            text_out = self._format_custom_template(
                raw_tpl,
                target_id=target_id,
                target_name=target_name,
                admin_id=admin_id,
                admin_name=admin_name,
                reason=reason,
                duration=duration,
                warns=warns,
                limit=limit,
                chat_title=message.chat.title or "Group",
            )
        elif reason and reason.strip():
            text_out = f"📝 <b>Reason:</b> {html.escape(reason.strip())}"

        if preview_prefix:
            text_out = f"{preview_prefix}\n{text_out}" if text_out else preview_prefix

        sent_msgs: list[Message] = []

        if sticker_id:
            try:
                if reply_to_msg:
                    sent_msgs.append(await message.reply_sticker(sticker_id))
                else:
                    sent_msgs.append(await bot.send_sticker(message.chat.id, sticker_id))
            except Exception:
                pass

        if text_out:
            try:
                if reply_to_msg:
                    sent_msgs.append(await message.reply(text_out, parse_mode="HTML", disable_web_page_preview=True))
                else:
                    sent_msgs.append(await bot.send_message(message.chat.id, text_out, parse_mode="HTML", disable_web_page_preview=True))
            except Exception:
                plain = re.sub(r"<[^>]+>", "", text_out)
                sent_msgs.append(await bot.send_message(message.chat.id, plain))

        if auto_delete_sec > 0 and sent_msgs:
            async def _cleanup(msgs: list[Message]):
                await asyncio.sleep(auto_delete_sec)
                for m in msgs:
                    try:
                        await m.delete()
                    except Exception:
                        pass
            asyncio.create_task(_cleanup(sent_msgs))

    # ---------- RUNTIME CHECKS ON EVERY GROUP MESSAGE ----------
    async def check_incoming_message(self, message: Message, bot: Bot) -> bool:
        if not message.from_user or message.from_user.is_bot:
            return False

        chat_id = message.chat.id
        uid = message.from_user.id
        pending_key = (chat_id, uid)

        # 0. Active interactive studio capture session (/change, Word Reactions, or Blacklist)
        pending = self._pending_input.get(pending_key)
        if pending:
            if time.time() > pending["expires"]:
                self._pending_input.pop(pending_key, None)
            elif await self._handle_pending_input(message, bot, pending_key, pending):
                return True

        text = (message.text or message.caption or "").strip()

        # 1. Federation Ban enforcement
        if not await self.is_tg_admin(bot, chat_id, uid):
            fban = await self.db.get_fban(uid)
            if fban:
                try:
                    await message.delete()
                except Exception:
                    pass
                try:
                    await bot.ban_chat_member(chat_id, uid)
                    await bot.send_message(
                        chat_id,
                        f"🚫 <b>Fed-Banned User Removed:</b> {html.escape(message.from_user.full_name)}\nReason: {html.escape(fban['reason'])}",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
                return True

        if not text or text.startswith("/"):
            return False

        # 2. Word Blacklist
        exempt = await self.is_tg_admin(bot, chat_id, uid) or await self.db.is_approved(chat_id, uid)
        if not exempt:
            blocked = await self.db.list_blacklist_words(chat_id)
            matched_word = None
            for word in blocked:
                if re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", text, re.IGNORECASE):
                    matched_word = word
                    break
            if matched_word:
                settings = await self.db.get_chat_settings(chat_id)
                mode = settings.get("blacklist_mode", "delete")
                try:
                    await message.delete()
                except Exception:
                    pass
                safe_name = html.escape(message.from_user.full_name)
                if mode == "warn":
                    cnt = await self.db.add_manual_warn(chat_id, uid, f"Blacklisted word: {matched_word}")
                    limit = settings.get("warn_limit", 3)
                    if cnt >= limit:
                        try:
                            await bot.restrict_chat_member(
                                chat_id, uid, permissions=ChatPermissions(can_send_messages=False),
                                until_date=datetime.now(timezone.utc) + timedelta(hours=1),
                            )
                            await self.db.reset_manual_warns(chat_id, uid)
                            await bot.send_message(chat_id, f"🔇 <b>{safe_name}</b> muted for 1h ({cnt}/{limit} warns).", parse_mode="HTML")
                        except Exception:
                            pass
                    else:
                        await bot.send_message(chat_id, f"⚠️ <b>{safe_name}</b> warned ({cnt}/{limit}) for using a blocked word.", parse_mode="HTML")
                elif mode == "mute":
                    try:
                        await bot.restrict_chat_member(
                            chat_id, uid, permissions=ChatPermissions(can_send_messages=False),
                            until_date=datetime.now(timezone.utc) + timedelta(hours=1),
                        )
                        await bot.send_message(chat_id, f"🔇 <b>{safe_name}</b> muted for 1h (blacklisted word).", parse_mode="HTML")
                    except Exception:
                        pass
                elif mode == "ban":
                    try:
                        await bot.ban_chat_member(chat_id, uid)
                        await bot.send_message(chat_id, f"🔨 <b>{safe_name}</b> banned (blacklisted word).", parse_mode="HTML")
                    except Exception:
                        pass
                return True

        # 3. Custom Word Triggers: Message Emoji Reactions + Sticker Replies + Text Replies
        filters = await self.db.list_filters(chat_id)
        for flt in filters:
            trig = flt["trigger_word"]
            if re.search(r"(?<!\w)" + re.escape(trig) + r"(?!\w)", text, re.IGNORECASE):
                r_custom = (flt.get("react_custom_id") or "").strip()
                r_emoji = (flt.get("react_emoji") or "").strip()
                is_big = bool(flt.get("react_big", False))
                if r_custom:
                    try:
                        await bot.set_message_reaction(
                            chat_id=chat_id,
                            message_id=message.message_id,
                            reaction=[ReactionTypeCustomEmoji(custom_emoji_id=r_custom)],
                            is_big=is_big,
                        )
                    except Exception:
                        if r_emoji:
                            try:
                                await bot.set_message_reaction(
                                    chat_id=chat_id,
                                    message_id=message.message_id,
                                    reaction=[ReactionTypeEmoji(emoji=r_emoji)],
                                    is_big=is_big,
                                )
                            except Exception:
                                pass
                elif r_emoji:
                    try:
                        await bot.set_message_reaction(
                            chat_id=chat_id,
                            message_id=message.message_id,
                            reaction=[ReactionTypeEmoji(emoji=r_emoji)],
                            is_big=is_big,
                        )
                    except Exception:
                        pass

                sticker_id = (flt.get("sticker_id") or "").strip()
                if sticker_id:
                    try:
                        await message.reply_sticker(sticker_id)
                    except Exception:
                        pass

                reply_raw = (flt.get("reply_text") or "").strip()
                if reply_raw:
                    rendered = (
                        reply_raw
                        .replace("{user}", _mention(uid, message.from_user.full_name))
                        .replace("{name}", html.escape(message.from_user.full_name or "Member"))
                        .replace("{chat}", html.escape(message.chat.title or "Group"))
                    )
                    try:
                        await message.reply(rendered, parse_mode="HTML", disable_web_page_preview=True)
                    except Exception:
                        try:
                            await message.reply(re.sub(r"<[^>]+>", "", rendered))
                        except Exception:
                            pass
                break

        return False

    # ---------- REGISTER COMMANDS ----------
    def _register(self) -> None:
        r = self.router
        grp = F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP})

        @r.chat_member()
        async def on_member_join(event: ChatMemberUpdated, bot: Bot):
            if event.new_chat_member.status == ChatMemberStatus.MEMBER:
                u = event.new_chat_member.user
                fban = await self.db.get_fban(u.id)
                if fban:
                    try:
                        await bot.ban_chat_member(event.chat.id, u.id)
                        await bot.send_message(
                            event.chat.id,
                            f"🚫 Auto-banned fed-banned user <b>{html.escape(u.full_name)}</b>.\nReason: {html.escape(fban['reason'])}",
                            parse_mode="HTML",
                        )
                    except Exception:
                        pass

        # ===== DIRECT SHORTCUT: /react, /unreact, /reacts =====
        @r.message(Command("react", "reacts"), grp)
        async def cmd_react(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return

            raw_html = message.html_text or ""
            arg_html = re.sub(r"^/reacts?(?:@\w+)?\s*", "", raw_html, count=1, flags=re.IGNORECASE).strip()
            plain_parts = (message.text or "").split(maxsplit=2)

            if len(plain_parts) < 2:
                text, kb = await self._build_react_home(message.chat.id)
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            trig = self._clean_trigger(plain_parts[1])
            if not trig:
                text, kb = await self._build_react_home(message.chat.id)
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            rest_plain = plain_parts[2].strip() if len(plain_parts) > 2 else ""

            if not rest_plain and message.reply_to_message:
                rep = message.reply_to_message
                if rep.sticker:
                    await self.db.upsert_filter(
                        message.chat.id, trig, sticker_id=rep.sticker.file_id, added_by=message.from_user.id
                    )
                    text, kb = await self._build_react_item_view(message.chat.id, trig, notice="Sticker attached!")
                    await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                    return
                if rep.html_text:
                    await self.db.upsert_filter(
                        message.chat.id, trig, reply_text=rep.html_text.strip(), added_by=message.from_user.id
                    )
                    text, kb = await self._build_react_item_view(message.chat.id, trig, notice="Reply text saved!")
                    await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                    return

            if not rest_plain:
                text, kb = await self._build_react_item_view(message.chat.id, trig)
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            std_e, cust_id = _extract_reaction_from_msg(message, inline_plain=rest_plain)
            if std_e or cust_id:
                await self.db.upsert_filter(
                    message.chat.id, trig, react_emoji=std_e, react_custom_id=cust_id, added_by=message.from_user.id
                )
                text, kb = await self._build_react_item_view(message.chat.id, trig, notice="Emoji reaction saved!")
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            idx = arg_html.lower().find(plain_parts[1].lower())
            reply_html = arg_html[idx + len(plain_parts[1]) :].strip() if idx != -1 else rest_plain
            await self.db.upsert_filter(
                message.chat.id, trig, reply_text=reply_html, added_by=message.from_user.id
            )
            text, kb = await self._build_react_item_view(message.chat.id, trig, notice="Reply text saved!")
            await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

        @r.message(Command("unreact", "rmreact"), grp)
        async def cmd_unreact(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) < 2:
                await message.reply("Usage: <code>/unreact &lt;word&gt;</code>", parse_mode="HTML")
                return
            trig = self._clean_trigger(parts[1])
            ok = await self.db.remove_filter(message.chat.id, trig)
            await message.reply(
                f"✅ Deleted trigger <code>{html.escape(trig)}</code>." if ok else f"No trigger found for <code>{html.escape(trig)}</code>.",
                parse_mode="HTML",
            )

        # ===== CALLBACKS: WORD REACTION STUDIO =====
        @r.callback_query(F.data.startswith("sreact:"))
        async def cb_react_studio(callback: CallbackQuery, bot: Bot):
            if not callback.message or not callback.from_user:
                return
            chat_id = callback.message.chat.id
            uid = callback.from_user.id

            if not await self.is_approved_admin(bot, chat_id, uid):
                await callback.answer("Only the owner or approved admins can manage word reactions.", show_alert=True)
                return

            parts = callback.data.split(":", 2)
            action = parts[1] if len(parts) > 1 else ""
            trig = parts[2] if len(parts) > 2 else ""

            if action == "close":
                self._pending_input.pop((chat_id, uid), None)
                try:
                    await callback.message.delete()
                except Exception:
                    pass
                await callback.answer()
                return

            if action == "home":
                self._pending_input.pop((chat_id, uid), None)
                text, kb = await self._build_react_home(chat_id)
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer()
                return

            if action == "new":
                self._pending_input[(chat_id, uid)] = {
                    "kind": "react",
                    "mode": "new_trigger",
                    "target": "",
                    "panel_msg_id": callback.message.message_id,
                    "expires": time.time() + 120,
                }
                prompt = (
                    f"➕ <b>{_sc('ADD TRIGGER WORD')}</b>\n"
                    f"<blockquote>"
                    f"Send the trigger word or short phrase in this chat now (for example: <code>soon</code> or <code>good night</code>).\n"
                    f"<i>Expires in 2 minutes. Send /cancel or tap Cancel below to abort.</i>"
                    f"</blockquote>"
                )
                kb = InlineKeyboardMarkup(
                    inline_keyboard=[[InlineKeyboardButton(text="✖️ Cancel", callback_data="sreact:home")]]
                )
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, prompt, kb)
                await callback.answer("Type your trigger word in chat now!")
                return

            if not trig:
                await callback.answer()
                return

            if action == "ed":
                self._pending_input.pop((chat_id, uid), None)
                text, kb = await self._build_react_item_view(chat_id, trig)
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer()
                return

            if action in ("em", "tx", "st"):
                mode = {"em": "emoji", "tx": "text", "st": "sticker"}[action]
                self._pending_input[(chat_id, uid)] = {
                    "kind": "react",
                    "mode": mode,
                    "target": trig,
                    "panel_msg_id": callback.message.message_id,
                    "expires": time.time() + 120,
                }
                if mode == "emoji":
                    prompt = (
                        f"😀 <b>{_sc('SEND EMOJI REACTION')}</b> for <code>{html.escape(trig)}</code>\n"
                        f"<blockquote>"
                        f"Send a single <b>emoji</b> (e.g. ⏳, 🔥, 👀, or a Premium emoji enabled in this group).\n"
                        f"<i>Sentinel will drop this reaction directly onto any message containing \"{html.escape(trig)}\".</i>"
                        f"</blockquote>"
                    )
                elif mode == "sticker":
                    prompt = (
                        f"🎭 <b>{_sc('SEND STICKER REPLY')}</b> for <code>{html.escape(trig)}</code>\n"
                        f"<blockquote>Send any <b>sticker</b> (static, animated, video, or Premium) in this chat now.</blockquote>"
                    )
                else:
                    prompt = (
                        f"✏️ <b>{_sc('SEND REPLY TEXT')}</b> for <code>{html.escape(trig)}</code>\n"
                        f"<blockquote>"
                        f"Send your reply message now (bold, italics, and <b>Premium emojis</b> are preserved).\n"
                        f"<b>Placeholders:</b> <code>{{user}}</code> <code>{{name}}</code> <code>{{chat}}</code>"
                        f"</blockquote>"
                    )
                kb = InlineKeyboardMarkup(
                    inline_keyboard=[[InlineKeyboardButton(text="✖️ Cancel", callback_data=f"sreact:ed:{trig}")]]
                )
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, prompt, kb)
                await callback.answer(f"Send your {mode} in chat now!")
                return

            if action == "bg":
                flt = await self.db.get_filter(chat_id, trig) or {}
                new_big = not bool(flt.get("react_big", False))
                await self.db.upsert_filter(chat_id, trig, react_big=new_big, added_by=uid)
                text, kb = await self._build_react_item_view(
                    chat_id, trig, notice=f"Big reaction animation {'ON' if new_big else 'OFF'}."
                )
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer(f"Big animation {'ON' if new_big else 'OFF'}")
                return

            if action in ("ce", "ct", "cs"):
                if action == "ce":
                    saved = await self.db.upsert_filter(chat_id, trig, react_emoji="", react_custom_id="", added_by=uid)
                    msg_n = "Emoji reaction cleared."
                elif action == "ct":
                    saved = await self.db.upsert_filter(chat_id, trig, reply_text="", added_by=uid)
                    msg_n = "Reply text cleared."
                else:
                    saved = await self.db.upsert_filter(chat_id, trig, sticker_id="", added_by=uid)
                    msg_n = "Sticker cleared."

                if not any((saved.get("reply_text"), saved.get("sticker_id"), saved.get("react_emoji"), saved.get("react_custom_id"))):
                    await self.db.remove_filter(chat_id, trig)

                text, kb = await self._build_react_item_view(chat_id, trig, notice=msg_n)
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer(msg_n)
                return

            if action == "dl":
                await self.db.remove_filter(chat_id, trig)
                text, kb = await self._build_react_home(chat_id, notice=f"Deleted trigger '{trig}'.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer("Trigger deleted.")
                return

        # ===== CALLBACKS: WORD BLACKLIST STUDIO =====
        @r.callback_query(F.data.startswith("sbl:"))
        async def cb_blacklist_studio(callback: CallbackQuery, bot: Bot):
            if not callback.message or not callback.from_user:
                return
            chat_id = callback.message.chat.id
            uid = callback.from_user.id

            if not await self.is_approved_admin(bot, chat_id, uid):
                await callback.answer("Only the owner or approved admins can manage the word blacklist.", show_alert=True)
                return

            parts = callback.data.split(":", 2)
            action = parts[1] if len(parts) > 1 else ""
            val = parts[2] if len(parts) > 2 else ""

            if action == "close":
                self._pending_input.pop((chat_id, uid), None)
                try:
                    await callback.message.delete()
                except Exception:
                    pass
                await callback.answer()
                return

            if action == "home":
                self._pending_input.pop((chat_id, uid), None)
                text, kb = await self._build_blacklist_home(chat_id)
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer()
                return

            if action == "mode" and val in {"delete", "warn", "mute", "ban"}:
                await self.db.update_chat_settings(chat_id, blacklist_mode=val)
                text, kb = await self._build_blacklist_home(chat_id, notice=f"Blacklist mode set to {val.upper()}.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer(f"Mode: {val.upper()}")
                return

            if action == "rm" and val:
                await self.db.remove_blacklist_word(chat_id, val)
                text, kb = await self._build_blacklist_home(chat_id, notice=f"Unblocked '{val}'.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer("Word removed.")
                return

            if action == "add":
                self._pending_input[(chat_id, uid)] = {
                    "kind": "bl",
                    "mode": "add_word",
                    "target": "",
                    "panel_msg_id": callback.message.message_id,
                    "expires": time.time() + 120,
                }
                prompt = (
                    f"➕ <b>{_sc('ADD BLOCKED WORD')}</b>\n"
                    f"<blockquote>"
                    f"Send the word or phrase to blacklist (separate multiple words with commas, e.g. <code>spam, scam link</code>).\n"
                    f"<i>Expires in 2 minutes. Send /cancel or tap Cancel below to abort.</i>"
                    f"</blockquote>"
                )
                kb = InlineKeyboardMarkup(
                    inline_keyboard=[[InlineKeyboardButton(text="✖️ Cancel", callback_data="sbl:home")]]
                )
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, prompt, kb)
                await callback.answer("Send word(s) to block now!")
                return

        # ===== @TGDNAbot-STYLE /info =====
        @r.message(Command("info"), grp)
        async def cmd_info(message: Message, bot: Bot):
            chat_id = message.chat.id
            uid, tg_user, err_msg = await self._resolve_info_target(message, bot)
            if err_msg or not uid:
                await message.reply(err_msg or "User not found.", parse_mode="HTML")
                return

            status_label = "Outside Group"
            custom_title = ""
            bio = ""
            photo_file_id = None
            photo_count = 0
            chat_obj = None

            try:
                cm = await bot.get_chat_member(chat_id, uid)
                if cm.user:
                    tg_user = cm.user
                if cm.status == ChatMemberStatus.CREATOR:
                    status_label = "Owner"
                elif cm.status == ChatMemberStatus.ADMINISTRATOR:
                    status_label = "Admin"
                elif cm.status == ChatMemberStatus.MEMBER:
                    status_label = "Member"
                elif cm.status == ChatMemberStatus.RESTRICTED:
                    status_label = "Muted / Restricted"
                elif cm.status == ChatMemberStatus.KICKED:
                    status_label = "Banned"
                elif cm.status == ChatMemberStatus.LEFT:
                    status_label = "Outside Group (Left)"
                custom_title = getattr(cm, "custom_title", "") or ""
            except Exception:
                status_label = "Outside Group"

            try:
                chat_obj = await bot.get_chat(uid)
                bio = (getattr(chat_obj, "bio", "") or "").strip()
            except Exception:
                chat_obj = None

            try:
                photos = await bot.get_user_profile_photos(uid, limit=1)
                photo_count = photos.total_count
                if photo_count > 0:
                    photo_file_id = photos.photos[0][-1].file_id
            except Exception:
                pass
            if not photo_file_id and chat_obj and getattr(chat_obj, "photo", None):
                photo_file_id = chat_obj.photo.big_file_id
                photo_count = max(photo_count, 1)

            db_name = ""
            db_username = ""
            global_msgs = 0
            global_rep = 0
            if self.db.pool:
                try:
                    async with self.db.pool.acquire() as conn:
                        g_row = await conn.fetchrow("""
                            SELECT
                                COALESCE(SUM(legacy_messages + live_messages), 0) AS g_msgs,
                                COALESCE(SUM(legacy_rep + live_rep), 0) AS g_rep,
                                (SELECT display_name FROM sentinel_members WHERE user_id=$1 ORDER BY last_seen DESC LIMIT 1) AS last_name,
                                (SELECT username FROM sentinel_members WHERE user_id=$1 AND username <> '' ORDER BY last_seen DESC LIMIT 1) AS last_user
                            FROM sentinel_members WHERE user_id=$1
                        """, uid)
                        if g_row:
                            global_msgs = int(g_row["g_msgs"] or 0)
                            global_rep = int(g_row["g_rep"] or 0)
                            db_name = g_row["last_name"] or ""
                            db_username = g_row["last_user"] or ""
                except Exception:
                    pass

            chat_name = ""
            if chat_obj:
                chat_name = " ".join(p for p in (getattr(chat_obj, "first_name", None), getattr(chat_obj, "last_name", None)) if p) or (getattr(chat_obj, "title", "") or "")

            full_name = (tg_user.full_name if tg_user else "") or chat_name or db_name or f"User {uid}"
            username = (tg_user.username if tg_user else "") or (getattr(chat_obj, "username", "") if chat_obj else "") or db_username or ""
            is_premium = bool(getattr(tg_user, "is_premium", False)) if tg_user else False
            is_bot = bool(getattr(tg_user, "is_bot", False)) if tg_user else False
            lang_code = (getattr(tg_user, "language_code", "") or "").upper() if tg_user else ""

            rank_data = await self.db.get_user_rank(chat_id, uid)
            is_approved = await self.db.is_approved(chat_id, uid)
            is_rose_adm = await self.db.is_rose_admin(chat_id, uid)
            fban = await self.db.get_fban(uid)
            warns = await self.db.get_manual_warns(chat_id, uid)
            st = await self.db.get_chat_settings(chat_id)
            warn_limit = st.get("warn_limit", 3)

            custom_e = await self.db.get_info_emojis(chat_id)
            e = {**DEFAULT_INFO_EMOJIS, **custom_e}

            role_badges = [status_label]
            if custom_title:
                role_badges.append(f"“{html.escape(custom_title)}”")
            if is_rose_adm:
                role_badges.append("Sentinel Mod")
            if is_approved:
                role_badges.append("Approved")

            if rank_data:
                lvl = rank_data["level"]
                rank_txt = f"#{rank_data['rank']}/{rank_data['total_members']}"
                chat_msgs = f"{rank_data['total_messages']:,}"
                g_msgs_txt = f"{max(global_msgs, rank_data['global_messages']):,}"
                rep_pts = f"{rank_data['rep']:,}"
            else:
                lvl = calc_level(global_msgs)["level"] if global_msgs > 0 else 1
                rank_txt = "Not in chat" if status_label.startswith("Outside") else "Unranked"
                chat_msgs = "0"
                g_msgs_txt = f"{global_msgs:,}"
                rep_pts = f"{global_rep:,}"

            acct_type = "Bot 🤖" if is_bot else ("Telegram Premium ✨" if is_premium else ("Standard" if tg_user else "External Account"))

            lines = [
                f"{e['header']} <b>{_sc('USER DNA DOSSIER')}</b>",
                f"<blockquote>"
                f"{e['user']} <b>{_sc('Name')}:</b> {_mention(uid, full_name)}\n"
                f"{e['id']} <b>{_sc('ID')}:</b> <code>{uid}</code>\n"
                f"{e['tag']} <b>{_sc('Username')}:</b> {f'@{html.escape(username)}' if username else '<i>None</i>'}\n"
                f"{e['premium']} <b>{_sc('Account')}:</b> {acct_type}"
                + (f"  •  <code>{html.escape(lang_code)}</code>" if lang_code else "") + "\n"
                f"{e['age']} <b>{_sc('Est. Created')}:</b> <code>{_estimate_account_age(uid)}</code>"
                + (f"  •  <b>{_sc('PFP')}:</b> {photo_count}" if photo_count else "")
                + "</blockquote>",
                f"<blockquote>"
                f"{e['role']} <b>{_sc('Group Role')}:</b> {' · '.join(role_badges)}\n"
                f"{e['stats']} <b>{_sc('Sentinel Rank')}:</b> <b>{rank_txt}</b>  •  <code>LVL {lvl}</code>\n"
                f"{e['rep']} <b>{_sc('Activity')}:</b> <b>{chat_msgs}</b> msgs  •  <b>{g_msgs_txt}</b> global  •  <b>{rep_pts}</b> rep\n"
                f"{e['shield']} <b>{_sc('Standing')}:</b> Warns <code>{warns}/{warn_limit}</code>  •  "
                f"{'🚫 <b>FED-BANNED</b>' if fban else '✅ Clean'}"
                + "</blockquote>",
            ]

            if bio:
                short_bio = html.escape(bio[:180] + ("…" if len(bio) > 180 else ""))
                lines.append(f"<blockquote>{e['bio']} <b>{_sc('Bio')}:</b> <i>{short_bio}</i></blockquote>")

            dossier = "\n".join(lines)
            profile_url = f"https://t.me/{username}" if username else f"tg://user?id={uid}"
            kb = InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text=f"👤 {_sc('Open Profile')}", url=profile_url)]]
            )

            if photo_file_id and len(dossier) <= 1020:
                try:
                    await message.reply_photo(photo=photo_file_id, caption=dossier, parse_mode="HTML", reply_markup=kb)
                    return
                except Exception:
                    pass

            await message.reply(dossier, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

        @r.message(Command("infoemoji"), grp)
        async def cmd_infoemoji(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            raw_html = message.html_text or ""
            body = re.sub(r"^/infoemoji(?:@\w+)?\s*", "", raw_html, count=1, flags=re.IGNORECASE).strip()
            parts = body.split(maxsplit=1)

            if not parts:
                slots = ", ".join(f"<code>{k}</code>" for k in DEFAULT_INFO_EMOJIS)
                await message.reply(
                    "✨ <b>Customize /info Premium Emojis</b>\n"
                    f"Slots: {slots}\n\n"
                    "<b>Usage:</b>\n"
                    "• <code>/infoemoji header &lt;your premium emoji&gt;</code>\n"
                    "• <code>/infoemoji reset</code> — restore defaults",
                    parse_mode="HTML",
                )
                return

            slot = parts[0].lower()
            if slot == "reset":
                await self.db.reset_info_emojis(message.chat.id)
                await message.reply("✅ Reset all <code>/info</code> emojis to defaults.", parse_mode="HTML")
                return

            if slot not in DEFAULT_INFO_EMOJIS or len(parts) < 2:
                await message.reply(
                    f"Unknown slot or missing emoji. Valid slots: {', '.join(DEFAULT_INFO_EMOJIS)}",
                    parse_mode="HTML",
                )
                return

            emoji_html = parts[1].strip()
            await self.db.set_info_emoji(message.chat.id, slot, emoji_html)
            await message.reply(f"✅ Updated <code>/info</code> <b>{slot}</b> icon to: {emoji_html}", parse_mode="HTML")

        # ===== UNIFIED INTERACTIVE STUDIO (/change) =====
        @r.message(Command("change"), grp)
        async def cmd_change(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return

            raw_html = message.html_text or ""
            rest_html = re.sub(r"^/change(?:@\w+)?\s*", "", raw_html, count=1, flags=re.IGNORECASE).strip()
            plain_parts = (message.text or "").split(maxsplit=2)

            if len(plain_parts) < 2:
                text, kb = await self._build_change_home(message.chat.id)
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            sub = plain_parts[1].lower().lstrip("/")

            if sub in ("list", "menu"):
                text, kb = await self._build_change_home(message.chat.id)
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            if sub in ("react", "reacts", "word", "words"):
                if len(plain_parts) >= 3 and plain_parts[2].strip():
                    trig = self._clean_trigger(plain_parts[2].split()[0])
                    text, kb = await self._build_react_item_view(message.chat.id, trig)
                else:
                    text, kb = await self._build_react_home(message.chat.id)
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            if sub in ("blacklist", "block", "bl"):
                text, kb = await self._build_blacklist_home(message.chat.id)
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            if sub == "reset":
                if len(plain_parts) < 3:
                    await message.reply("Usage: <code>/change reset kick</code>", parse_mode="HTML")
                    return
                target_cmd = plain_parts[2].strip().lower().lstrip("/")
                await self.db.delete_custom_reply(message.chat.id, target_cmd)
                await message.reply(f"✅ Restored default reply for <code>/{html.escape(target_cmd)}</code>.", parse_mode="HTML")
                return

            if sub not in EDITABLE_CMDS:
                await message.reply(
                    f"❌ <code>/{html.escape(sub)}</code> is not editable.\n"
                    "Send <code>/change</code> to open the interactive studio.",
                    parse_mode="HTML",
                )
                return

            inline_html = re.sub(r"^/?" + re.escape(sub) + r"\s*", "", rest_html, count=1, flags=re.IGNORECASE).strip()

            if not inline_html and not message.reply_to_message:
                text, kb = await self._build_change_cmd_view(message.chat.id, sub)
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            if inline_html.lower() == "reset":
                await self.db.delete_custom_reply(message.chat.id, sub)
                text, kb = await self._build_change_cmd_view(message.chat.id, sub, notice="Restored default.")
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            if inline_html.lower() == "nosticker":
                await self.db.set_custom_reply(message.chat.id, sub, text_html=None, sticker_id="", updated_by=message.from_user.id)
                text, kb = await self._build_change_cmd_view(message.chat.id, sub, notice="Sticker removed.")
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            sticker_id: Optional[str] = None
            text_html: Optional[str] = inline_html if inline_html else None

            if message.reply_to_message:
                rep = message.reply_to_message
                if rep.sticker:
                    sticker_id = rep.sticker.file_id
                if not text_html and (rep.html_text or rep.caption):
                    text_html = (rep.html_text or "").strip()

            await self.db.set_custom_reply(
                message.chat.id, sub, text_html=text_html, sticker_id=sticker_id, updated_by=message.from_user.id
            )
            text, kb = await self._build_change_cmd_view(message.chat.id, sub, notice="Saved!")
            await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

        @r.callback_query(F.data.startswith("schange:"))
        async def cb_change_studio(callback: CallbackQuery, bot: Bot):
            if not callback.message or not callback.from_user:
                return
            chat_id = callback.message.chat.id
            uid = callback.from_user.id

            if not await self.is_approved_admin(bot, chat_id, uid):
                await callback.answer("Only the owner or approved admins can edit command reactions.", show_alert=True)
                return

            parts = callback.data.split(":")
            action = parts[1] if len(parts) > 1 else ""
            cmd = parts[2] if len(parts) > 2 else ""

            if action == "close":
                self._pending_input.pop((chat_id, uid), None)
                try:
                    await callback.message.delete()
                except Exception:
                    pass
                await callback.answer()
                return

            if action == "home":
                self._pending_input.pop((chat_id, uid), None)
                text, kb = await self._build_change_home(chat_id)
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer()
                return

            if cmd not in EDITABLE_CMDS:
                await callback.answer("Unknown command.", show_alert=True)
                return

            if action == "cmd":
                self._pending_input.pop((chat_id, uid), None)
                text, kb = await self._build_change_cmd_view(chat_id, cmd)
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer()
                return

            if action == "cancel":
                self._pending_input.pop((chat_id, uid), None)
                text, kb = await self._build_change_cmd_view(chat_id, cmd, notice="Cancelled.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer()
                return

            if action in ("settext", "setsticker"):
                mode = "text" if action == "settext" else "sticker"
                self._pending_input[(chat_id, uid)] = {
                    "kind": "change",
                    "mode": mode,
                    "target": cmd,
                    "panel_msg_id": callback.message.message_id,
                    "expires": time.time() + 120,
                }
                if mode == "text":
                    prompt = (
                        f"✏️ <b>{_sc(f'SEND NEW /{cmd.upper()} MESSAGE')}</b>\n"
                        f"<blockquote>"
                        f"Send your new message in this chat now (bold, italics, and <b>Premium emojis</b> are preserved).\n\n"
                        f"<b>Variables:</b> <code>{{user}}</code> <code>{{admin}}</code> <code>{{reason}}</code> "
                        f"<code>{{duration}}</code> <code>{{warns}}</code> <code>{{limit}}</code>\n"
                        f"<i>Expires in 2 minutes. Send /cancel or tap Cancel below to abort.</i>"
                        f"</blockquote>"
                    )
                else:
                    prompt = (
                        f"🎭 <b>{_sc(f'SEND STICKER FOR /{cmd.upper()}')}</b>\n"
                        f"<blockquote>"
                        f"Send any <b>sticker</b> (static, animated, video, or Premium) in this chat now.\n"
                        f"<i>Expires in 2 minutes. Send /cancel or tap Cancel below to abort.</i>"
                        f"</blockquote>"
                    )
                kb = InlineKeyboardMarkup(
                    inline_keyboard=[[InlineKeyboardButton(text="✖️ Cancel", callback_data=f"schange:cancel:{cmd}")]]
                )
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, prompt, kb)
                await callback.answer(f"Send your new {mode} in chat now!")
                return

            if action == "clrsticker":
                cur = await self.db.get_custom_reply(chat_id, cmd)
                if cur and not (cur.get("text_html") or "").strip():
                    await self.db.delete_custom_reply(chat_id, cmd)
                else:
                    await self.db.set_custom_reply(chat_id, cmd, text_html=None, sticker_id="", updated_by=uid)
                text, kb = await self._build_change_cmd_view(chat_id, cmd, notice="Sticker cleared.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer("Sticker removed.")
                return

            if action == "clrtext":
                await self.db.set_custom_reply(chat_id, cmd, text_html="", sticker_id=None, updated_by=uid)
                text, kb = await self._build_change_cmd_view(chat_id, cmd, notice="Switched to sticker-only.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer("Text cleared — sticker-only active.")
                return

            if action == "reset":
                await self.db.delete_custom_reply(chat_id, cmd)
                text, kb = await self._build_change_cmd_view(chat_id, cmd, notice="Restored default.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer("Reset to default.")
                return

            if action == "preview":
                await self._send_action_reply(
                    bot,
                    callback.message,
                    cmd,
                    target_id=uid,
                    target_name=callback.from_user.full_name,
                    reason="Sample reason preview",
                    duration="for 1h",
                    warns=2,
                    limit=3,
                    reply_to_msg=False,
                    auto_delete_sec=12,
                    preview_prefix=f"👁 <i>{_sc(f'PREVIEW OF /{cmd.upper()} (auto-clears in 12s)')}</i>",
                )
                await callback.answer("Preview posted!")
                return

        # ===== OWNER-ONLY APPROVAL & AI MODERATION TOGGLE =====
        @r.message(Command("grantadmin"), grp)
        async def cmd_grantadmin(message: Message, bot: Bot):
            if not message.from_user or not await self.is_owner(bot, message.chat.id, message.from_user.id):
                await message.reply("Only the group owner can approve admins for Sentinel moderation commands.")
                return
            uid, name, _ = await self._extract_target(message)
            if not uid:
                await message.reply("Reply to an admin's message (or pass their user ID): <code>/grantadmin</code>", parse_mode="HTML")
                return
            await self.db.grant_rose_admin(message.chat.id, uid, name, message.from_user.id)
            await message.reply(f"✅ <b>{html.escape(name)}</b> is now owner-approved to use ban, fban, mute, warn, blacklist, filter, react, purge, and /change commands.", parse_mode="HTML")

        @r.message(Command("revokeadmin"), grp)
        async def cmd_revokeadmin(message: Message, bot: Bot):
            if not message.from_user or not await self.is_owner(bot, message.chat.id, message.from_user.id):
                return
            uid, name, _ = await self._extract_target(message)
            if not uid:
                await message.reply("Reply to an admin's message or pass their user ID: <code>/revokeadmin</code>", parse_mode="HTML")
                return
            await self.db.revoke_rose_admin(message.chat.id, uid)
            await message.reply(f"🚫 Revoked owner-approved admin tools from <b>{html.escape(name)}</b>.", parse_mode="HTML")

        @r.message(Command("approvedadmins"), grp)
        async def cmd_approvedadmins(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            rows = await self.db.list_rose_admins(message.chat.id)
            if not rows:
                await message.reply("No owner-approved admins yet. The owner can reply to an admin with <code>/grantadmin</code>.", parse_mode="HTML")
                return
            lines = "\n".join(f"• <b>{html.escape(x['display_name'])}</b> (<code>{x['user_id']}</code>)" for x in rows)
            await message.reply(f"🛡 <b>Owner-Approved Admins:</b>\n{lines}", parse_mode="HTML")

        @r.message(Command("aimod"), grp)
        async def cmd_aimod(message: Message, bot: Bot):
            if not message.from_user or not await self.is_owner(bot, message.chat.id, message.from_user.id):
                await message.reply("Only the group owner can toggle AI abusive-language moderation.")
                return
            parts = (message.text or "").split()
            if len(parts) < 2 or parts[1].lower() not in {"on", "off"}:
                st = await self.db.get_chat_settings(message.chat.id)
                state = "ON" if st["ai_mod_enabled"] else "OFF"
                await message.reply(f"AI abusive-language moderation is currently <b>{state}</b>.\nUse <code>/aimod on</code> or <code>/aimod off</code>.", parse_mode="HTML")
                return
            enabled = parts[1].lower() == "on"
            await self.db.update_chat_settings(message.chat.id, ai_mod_enabled=enabled)
            await message.reply(f"✅ AI abusive-language auto-moderation turned <b>{'ON' if enabled else 'OFF'}</b>.", parse_mode="HTML")

        # ===== MODERATION: BAN, UNBAN, KICK, MUTE, UNMUTE, WARN =====
        @r.message(Command("ban"), grp)
        async def cmd_ban(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, reason = await self._extract_target(message)
            if not uid:
                await message.reply("Reply to a user or pass their ID/@username: <code>/ban [reason]</code>", parse_mode="HTML")
                return
            if await self.is_tg_admin(bot, message.chat.id, uid):
                await message.reply("Cannot ban a group admin.")
                return
            try:
                await bot.ban_chat_member(message.chat.id, uid)
                await self._send_action_reply(bot, message, "ban", target_id=uid, target_name=name, reason=reason)
            except Exception as e:
                await message.reply(f"Failed to ban: {e}")

        @r.message(Command("unban"), grp)
        async def cmd_unban(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, reason = await self._extract_target(message)
            if not uid:
                await message.reply("Usage: reply or <code>/unban &lt;user_id&gt;</code>", parse_mode="HTML")
                return
            try:
                await bot.unban_chat_member(message.chat.id, uid, only_if_banned=True)
                await self._send_action_reply(bot, message, "unban", target_id=uid, target_name=name, reason=reason)
            except Exception as e:
                await message.reply(f"Failed to unban: {e}")

        @r.message(Command("kick"), grp)
        async def cmd_kick(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, reason = await self._extract_target(message)
            if not uid:
                await message.reply("Reply to a user or pass their ID/@username: <code>/kick [reason]</code>", parse_mode="HTML")
                return
            if await self.is_tg_admin(bot, message.chat.id, uid):
                await message.reply("Cannot kick a group admin.")
                return
            try:
                await bot.ban_chat_member(message.chat.id, uid)
                await bot.unban_chat_member(message.chat.id, uid)
                await self._send_action_reply(bot, message, "kick", target_id=uid, target_name=name, reason=reason)
            except Exception as e:
                await message.reply(f"Failed to kick: {e}")

        @r.message(Command("mute"), grp)
        async def cmd_mute(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, rest = await self._extract_target(message)
            if not uid:
                await message.reply("Reply to a user: <code>/mute [10m|2h|1d] [reason]</code>", parse_mode="HTML")
                return
            if await self.is_tg_admin(bot, message.chat.id, uid):
                await message.reply("Cannot mute a group admin.")
                return
            dur = None
            reason = rest
            dur_token = ""
            if rest:
                first, *tail = rest.split(maxsplit=1)
                parsed = _parse_duration(first)
                if parsed:
                    dur = parsed
                    dur_token = first
                    reason = tail[0].strip() if tail else ""
            until = (datetime.now(timezone.utc) + dur) if dur else None
            try:
                await bot.restrict_chat_member(
                    message.chat.id, uid,
                    permissions=ChatPermissions(can_send_messages=False),
                    until_date=until,
                )
                dur_txt = f"for {dur_token}" if dur else "permanently"
                await self._send_action_reply(
                    bot, message, "mute", target_id=uid, target_name=name, reason=reason, duration=dur_txt
                )
            except Exception as e:
                await message.reply(f"Failed to mute: {e}")

        @r.message(Command("unmute"), grp)
        async def cmd_unmute(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, reason = await self._extract_target(message)
            if not uid:
                return
            try:
                await bot.restrict_chat_member(message.chat.id, uid, permissions=UNMUTE_PERMS)
                await self._send_action_reply(bot, message, "unmute", target_id=uid, target_name=name, reason=reason)
            except Exception as e:
                await message.reply(f"Failed to unmute: {e}")

        @r.message(Command("warn"), grp)
        async def cmd_warn(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, reason = await self._extract_target(message)
            if not uid or await self.is_tg_admin(bot, message.chat.id, uid):
                return
            st = await self.db.get_chat_settings(message.chat.id)
            limit = st.get("warn_limit", 3)
            cnt = await self.db.add_manual_warn(message.chat.id, uid, reason)
            if cnt >= limit:
                try:
                    await bot.restrict_chat_member(
                        message.chat.id, uid,
                        permissions=ChatPermissions(can_send_messages=False),
                        until_date=datetime.now(timezone.utc) + timedelta(hours=1),
                    )
                    await self.db.reset_manual_warns(message.chat.id, uid)
                    await self._send_action_reply(
                        bot, message, "mute",
                        target_id=uid, target_name=name,
                        reason=reason or f"Reached {cnt}/{limit} warns",
                        duration="for 1h", warns=cnt, limit=limit,
                    )
                except Exception as e:
                    await message.reply(f"Warned ({cnt}/{limit}), mute failed: {e}")
            else:
                await self._send_action_reply(
                    bot, message, "warn",
                    target_id=uid, target_name=name, reason=reason, warns=cnt, limit=limit,
                )

        @r.message(Command("resetwarns"), grp)
        async def cmd_resetwarns(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, reason = await self._extract_target(message)
            if not uid:
                return
            await self.db.reset_manual_warns(message.chat.id, uid)
            await self._send_action_reply(bot, message, "resetwarns", target_id=uid, target_name=name, reason=reason)

        # ===== FEDERATION BANS (/fban, /unfban, /fbanlist) =====
        @r.message(Command("fban"), grp)
        async def cmd_fban(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, reason = await self._extract_target(message)
            if not uid:
                await message.reply("Reply to a user or pass their ID: <code>/fban [reason]</code>", parse_mode="HTML")
                return
            if await self.is_tg_admin(bot, message.chat.id, uid):
                await message.reply("Cannot fban an admin.")
                return
            await self.db.add_fban(uid, name, reason or "Federated ban", message.from_user.id)
            try:
                await bot.ban_chat_member(message.chat.id, uid)
            except Exception:
                pass
            await self._send_action_reply(bot, message, "fban", target_id=uid, target_name=name, reason=reason or "Federated ban")

        @r.message(Command("unfban"), grp)
        async def cmd_unfban(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, reason = await self._extract_target(message)
            if not uid:
                await message.reply("Usage: reply or <code>/unfban &lt;user_id&gt;</code>", parse_mode="HTML")
                return
            await self.db.remove_fban(uid)
            try:
                await bot.unban_chat_member(message.chat.id, uid, only_if_banned=True)
            except Exception:
                pass
            await self._send_action_reply(bot, message, "unfban", target_id=uid, target_name=name, reason=reason)

        @r.message(Command("fbanlist"), grp)
        async def cmd_fbanlist(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            rows = await self.db.list_fbans()
            if not rows:
                await message.reply("No federated bans recorded.")
                return
            lines = "\n".join(f"• <b>{html.escape(x['display_name'])}</b> (<code>{x['user_id']}</code>) — {html.escape(x['reason'])}" for x in rows)
            await message.reply(f"🌐 <b>Federated Ban List:</b>\n{lines}", parse_mode="HTML")

        # ===== WORD BLACKLIST (/addblock, /rmblock, /blacklist, /blacklistmode) =====
        @r.message(Command("addblock"), grp)
        async def cmd_addblock(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) < 2 or not parts[1].strip():
                await message.reply("Usage: <code>/addblock &lt;word or phrase&gt;</code>", parse_mode="HTML")
                return
            word = parts[1].strip().lower()
            await self.db.add_blacklist_word(message.chat.id, word, message.from_user.id)
            await message.reply(f"🚫 Added <code>{html.escape(word)}</code> to this group's word blacklist.", parse_mode="HTML")

        @r.message(Command("rmblock"), grp)
        async def cmd_rmblock(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) < 2:
                return
            word = parts[1].strip().lower()
            removed = await self.db.remove_blacklist_word(message.chat.id, word)
            await message.reply(
                f"✅ Removed <code>{html.escape(word)}</code> from blacklist." if removed else f"<code>{html.escape(word)}</code> was not in the blacklist.",
                parse_mode="HTML",
            )

        @r.message(Command("blacklist"), grp)
        async def cmd_blacklist(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            text, kb = await self._build_blacklist_home(message.chat.id)
            await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

        @r.message(Command("blacklistmode"), grp)
        async def cmd_blacklistmode(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split()
            if len(parts) < 2 or parts[1].lower() not in {"delete", "warn", "mute", "ban"}:
                await message.reply("Usage: <code>/blacklistmode delete|warn|mute|ban</code>", parse_mode="HTML")
                return
            mode = parts[1].lower()
            await self.db.update_chat_settings(message.chat.id, blacklist_mode=mode)
            await message.reply(f"✅ Word blacklist action set to <b>{mode}</b>.", parse_mode="HTML")

        # ===== CUSTOM AUTO-REPLY FILTERS (/filter, /stop, /filters) =====
        @r.message(Command("filter"), grp)
        async def cmd_filter(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            raw_html = message.html_text or ""
            arg_html = re.sub(r"^/filter(?:@\w+)?\s*", "", raw_html, count=1, flags=re.IGNORECASE).strip()
            plain_arg = ((message.text or "").split(maxsplit=1)[1].strip()) if len((message.text or "").split(maxsplit=1)) > 1 else ""

            if not plain_arg:
                await message.reply(
                    "Usage:\n• <code>/filter rules Be respectful!</code>\n• Or reply to a message/sticker with <code>/filter rules</code>\n• Tip: Open <code>/change</code> → <b>⚡ Word Reactions</b> for the interactive studio!",
                    parse_mode="HTML",
                )
                return

            if message.reply_to_message:
                rep = message.reply_to_message
                trigger = self._clean_trigger(plain_arg)
                if rep.sticker:
                    await self.db.upsert_filter(message.chat.id, trigger, sticker_id=rep.sticker.file_id, added_by=message.from_user.id)
                    await message.reply(f"✅ Saved sticker filter for <code>{html.escape(trigger)}</code>.", parse_mode="HTML")
                    return
                if rep.html_text or rep.caption:
                    reply_text = (rep.html_text or "").strip()
                    await self.db.upsert_filter(message.chat.id, trigger, reply_text=reply_text, added_by=message.from_user.id)
                    await message.reply(f"✅ Saved filter for <code>{html.escape(trigger)}</code>.", parse_mode="HTML")
                    return

            try:
                tokens = shlex.split(plain_arg)
            except ValueError:
                tokens = plain_arg.split()
            if len(tokens) < 2:
                await message.reply("Provide both a trigger word and a reply message, e.g. <code>/filter rules Welcome!</code>", parse_mode="HTML")
                return
            trigger = self._clean_trigger(tokens[0])
            idx = arg_html.lower().find(tokens[0].lower())
            reply_text = arg_html[idx + len(tokens[0]) :].lstrip(' "\'').strip()

            await self.db.upsert_filter(message.chat.id, trigger, reply_text=reply_text, added_by=message.from_user.id)
            await message.reply(f"✅ Saved filter for <code>{html.escape(trigger)}</code>.", parse_mode="HTML")

        @r.message(Command("stop"), grp)
        async def cmd_stop_filter(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) < 2:
                return
            trig = self._clean_trigger(parts[1])
            ok = await self.db.remove_filter(message.chat.id, trig)
            await message.reply(
                f"✅ Removed filter <code>{html.escape(trig)}</code>." if ok else f"No filter found for <code>{html.escape(trig)}</code>.",
                parse_mode="HTML",
            )

        @r.message(Command("filters"), grp)
        async def cmd_filters(message: Message):
            rows = await self.db.list_filters(message.chat.id)
            if not rows:
                await message.reply("No custom filters or word reactions set in this group yet.")
                return
            lines = []
            for x in rows:
                tags = []
                if x.get("react_emoji") or x.get("react_custom_id"):
                    tags.append(x.get("react_emoji") or "emoji")
                if x.get("reply_text"):
                    tags.append("text")
                if x.get("sticker_id"):
                    tags.append("sticker")
                lines.append(f"• <code>{html.escape(x['trigger_word'])}</code> ({' + '.join(tags) or 'active'})")
            await message.reply(f"💬 <b>Active Group Triggers &amp; Reactions:</b>\n" + "\n".join(lines), parse_mode="HTML")

        # ===== PURGE & DELETE (/del, /purge, /spurge) =====
        @r.message(Command("del"), grp)
        async def cmd_del(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            if not message.reply_to_message:
                await message.reply("Reply to a message with <code>/del [reason]</code> to delete it.", parse_mode="HTML")
                return

            parts = (message.text or "").split(maxsplit=1)
            reason = parts[1].strip() if len(parts) > 1 else ""
            target_u = message.reply_to_message.from_user
            target_id = target_u.id if target_u else None
            target_name = target_u.full_name if target_u else "Member"

            for mid in (message.reply_to_message.message_id, message.message_id):
                try:
                    await bot.delete_message(message.chat.id, mid)
                except Exception:
                    pass

            custom = await self.db.get_custom_reply(message.chat.id, "del")
            if custom or reason:
                await self._send_action_reply(
                    bot, message, "del",
                    target_id=target_id, target_name=target_name, reason=reason,
                    reply_to_msg=False,
                )

        @r.message(Command("purge", "spurge"), grp)
        async def cmd_purge(message: Message, bot: Bot):
            is_anon_admin = bool(message.sender_chat and message.sender_chat.id == message.chat.id)
            if not is_anon_admin:
                if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                    return

            try:
                me = await bot.get_chat_member(message.chat.id, bot.id)
                if me.status != ChatMemberStatus.ADMINISTRATOR or getattr(me, "can_delete_messages", None) is False:
                    await message.reply("⚠️ I need the <b>Delete messages</b> admin permission to purge messages.", parse_mode="HTML")
                    return
            except Exception:
                pass

            parts = (message.text or "").split()
            silent = parts[0].lower().startswith("/spurge")
            count = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
            reason = " ".join(parts[2:]) if (count is not None and len(parts) > 2) else (" ".join(parts[1:]) if (count is None and len(parts) > 1) else "")

            end_id = message.message_id
            if message.reply_to_message:
                start_id = message.reply_to_message.message_id
                if count:
                    ids = list(range(start_id, min(end_id, start_id + count))) + [end_id]
                else:
                    ids = list(range(start_id, end_id + 1))
            elif count:
                ids = list(range(max(1, end_id - count), end_id + 1))
            else:
                await message.reply(
                    "Reply to a message with <code>/purge</code>, or pass a number like <code>/purge 20</code>.",
                    parse_mode="HTML",
                )
                return

            ids = sorted(set(ids))[-500:]
            chat_id = message.chat.id

            for i in range(0, len(ids), 100):
                chunk = ids[i : i + 100]
                try:
                    await bot.delete_messages(chat_id, chunk)
                except Exception:
                    for mid in chunk:
                        try:
                            await bot.delete_message(chat_id, mid)
                        except Exception:
                            pass

            if not silent:
                await self._send_action_reply(
                    bot, message, "purge", reason=reason, reply_to_msg=False, auto_delete_sec=4
                )
