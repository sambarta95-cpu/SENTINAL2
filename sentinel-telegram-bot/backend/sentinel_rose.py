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


# Ordered metadata for the interactive /change panel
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
        # In-memory capture sessions for /change interactive buttons: (chat_id, admin_id) -> session dict
        self._pending_change: dict[tuple[int, int], dict[str, Any]] = {}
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

    # ---------- INTERACTIVE /change STUDIO HELPERS ----------
    async def _build_change_home(self, chat_id: int) -> tuple[str, InlineKeyboardMarkup]:
        saved_rows = await self.db.list_custom_replies(chat_id)
        customized = {r["cmd_name"] for r in saved_rows if r.get("text_html") or r.get("sticker_id")}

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
        kb_rows.append([InlineKeyboardButton(text="✖️ Close", callback_data="schange:close")])

        count = len(customized)
        text = (
            f"🎨 <b>{_sc('COMMAND REACTION STUDIO')}</b>\n"
            f"<blockquote>"
            f"Customize the exact reply text, <b>Premium emojis</b>, and <b>stickers</b> Sentinel sends for each moderation action.\n\n"
            f"• <b>●</b> Customized (<b>{count}/{len(CMD_META)}</b>)   • <b>○</b> Default\n"
            f"• Tap any command below to edit or preview."
            f"</blockquote>"
        )
        return text, InlineKeyboardMarkup(inline_keyboard=kb_rows)

    async def _build_change_cmd_view(
        self, chat_id: int, cmd: str, notice: str = ""
    ) -> tuple[str, InlineKeyboardMarkup]:
        icon, label = CMD_META_MAP[cmd]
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
            InlineKeyboardButton(text="⬅️ All Commands", callback_data="schange:home"),
            InlineKeyboardButton(text="✖️ Close", callback_data="schange:close"),
        ])
        return text, InlineKeyboardMarkup(inline_keyboard=rows)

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

    async def _handle_pending_change_input(
        self, message: Message, bot: Bot, pending_key: tuple[int, int], pending: dict[str, Any]
    ) -> bool:
        chat_id, uid = pending_key
        cmd = pending["cmd"]
        mode = pending["mode"]
        panel_id = pending["panel_msg_id"]
        plain = (message.text or "").strip()

        # Allow /cancel or another slash command to gracefully exit capture mode
        if plain.startswith("/"):
            self._pending_change.pop(pending_key, None)
            if plain.lower().startswith("/cancel"):
                try:
                    await message.delete()
                except Exception:
                    pass
                text, kb = await self._build_change_cmd_view(chat_id, cmd, notice="Edit cancelled.")
                await self._safe_edit_panel(bot, chat_id, panel_id, text, kb)
                return True
            return False

        # Smart capture: accept sticker OR formatted HTML text (with Premium emojis)
        if message.sticker:
            await self.db.set_custom_reply(
                chat_id, cmd, text_html=None, sticker_id=message.sticker.file_id, updated_by=uid
            )
            self._pending_change.pop(pending_key, None)
            try:
                await message.delete()
            except Exception:
                pass
            text, kb = await self._build_change_cmd_view(chat_id, cmd, notice="Sticker attached!")
            await self._safe_edit_panel(bot, chat_id, panel_id, text, kb)
            return True

        if message.html_text:
            new_html = message.html_text.strip()
            await self.db.set_custom_reply(
                chat_id, cmd, text_html=new_html, sticker_id=None, updated_by=uid
            )
            self._pending_change.pop(pending_key, None)
            try:
                await message.delete()
            except Exception:
                pass
            text, kb = await self._build_change_cmd_view(chat_id, cmd, notice="Custom reply saved!")
            await self._safe_edit_panel(bot, chat_id, panel_id, text, kb)
            return True

        # Non-text / non-sticker message while waiting
        if mode == "sticker":
            hint = await message.reply("Send a <b>sticker</b> (static, animated, or Premium), or tap Cancel.", parse_mode="HTML")
        else:
            hint = await message.reply("Send a <b>text message</b> (emojis & formatting supported), or tap Cancel.", parse_mode="HTML")

        async def _del_hint(m: Message):
            await asyncio.sleep(4)
            try:
                await m.delete()
            except Exception:
                pass
        asyncio.create_task(_del_hint(hint))
        return True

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

        text_out
