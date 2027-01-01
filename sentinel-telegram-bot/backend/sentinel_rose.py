from sentinel_tags import sync_auto_tag
import asyncio
import html
import os
import re
import shlex
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
import aiohttp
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
    User,
)
from sentinel_db import SentinelDB, calc_level
from sentinel_ui import update_command_context


def _parse_id_set(env_name: str) -> set[int]:
    raw = os.getenv(env_name, "")
    return {int(x.strip()) for x in raw.split(",") if x.strip().lstrip("-").isdigit()}


def _parse_duration(token: str) -> Optional[timedelta]:
    m = re.fullmatch(r"(\d+)([smhdw])", token.lower())
    if not m:
        return None
    val = int(m.group(1))
    unit = m.group(2)
    return {
        "s": timedelta(seconds=val),
        "m": timedelta(minutes=val),
        "h": timedelta(hours=val),
        "d": timedelta(days=val),
        "w": timedelta(weeks=val),
    }[unit]


def _utf16_slice(text: str, offset: int, length: int) -> str:
    raw = text.encode("utf-16-le")
    return raw[offset * 2 : (offset + length) * 2].decode("utf-16-le", errors="ignore")


def _extract_reaction_from_msg(message: Message, inline_plain: Optional[str] = None) -> tuple[str, str]:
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

LOCK_META: list[tuple[str, str, str]] = [
    ("links", "🔗", "Links"),
    ("forwards", "↪️", "Forwards"),
    ("stickers", "🎭", "Stickers"),
    ("gifs", "🎞", "GIFs"),
    ("media", "🖼", "Media"),
    ("voice", "🎙", "Voice"),
    ("polls", "📊", "Polls"),
    ("bots", "🤖", "Bots"),
    ("contacts", "📇", "Contacts"),
    ("all", "⛔", "Lock All"),
]
VALID_LOCK_TYPES = {k for k, _, _ in LOCK_META}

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

DEFAULT_WELCOME = "👋 Welcome to <b>{chat}</b>, {mention}!\nYou're member <b>#{count}</b> — make yourself at home."
DEFAULT_GOODBYE = "👋 <b>{fullname}</b> left the group."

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

LINK_RE = re.compile(r"(https?://|www\.|t\.me/|telegram\.me/|telegram\.dog/)", re.IGNORECASE)
ADMIN_REPORT_RE = re.compile(r"(?<!\w)@admins?(?!\w)", re.IGNORECASE)


def _mention(user_id: Optional[int], name: str) -> str:
    safe = html.escape(name or "Member")
    if user_id:
        return f'<a href="tg://user?id={user_id}"><b>{safe}</b></a>'
    return f"<b>{safe}</b>"


def _msg_link(chat_id: int, message_id: int, username: Optional[str] = None) -> Optional[str]:
    if username:
        return f"https://t.me/{username}/{message_id}"
    s = str(chat_id)
    if s.startswith("-100"):
        return f"https://t.me/c/{s[4:]}/{message_id}"
    return None


def _extract_media(msg: Message) -> tuple[str, str]:
    if msg.photo:
        return "photo", msg.photo[-1].file_id
    if msg.animation:
        return "animation", msg.animation.file_id
    if msg.video:
        return "video", msg.video.file_id
    if msg.sticker:
        return "sticker", msg.sticker.file_id
    return "", ""


class SentinelRoseHandlers:
    def __init__(self, db: SentinelDB):
        self.db = db
        self.router = Router(name="sentinel_rose")
        self.owner_ids = _parse_id_set("OWNER_ID") | _parse_id_set("AUTHORIZED_IDS")
        self._pending_input: dict[tuple[int, int], dict[str, Any]] = {}
        self._greet_dedup: dict[tuple[int, int, str], float] = {}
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

    async def can_promote(self, bot: Bot, chat_id: int, user_id: int) -> bool:
        if user_id in self.owner_ids:
            return True
        try:
            m = await bot.get_chat_member(chat_id, user_id)
            return m.status == ChatMemberStatus.CREATOR or (
                m.status == ChatMemberStatus.ADMINISTRATOR and bool(getattr(m, "can_promote_members", False))
            )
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

    # ---------- SHARED HELPERS ----------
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

    async def _flash_hint(self, message: Message, text: str, delay: int = 4) -> None:
        try:
            hint = await message.reply(text, parse_mode="HTML")
        except Exception:
            return

        async def _del(m: Message):
            await asyncio.sleep(delay)
            try:
                await m.delete()
            except Exception:
                pass

        asyncio.create_task(_del(hint))

    async def _set_member_tag_api(self, bot: Bot, chat_id: int, user_id: int, tag: str) -> tuple[bool, str]:
        """Sets a regular member tag via Telegram Bot API setChatMemberTag (with aiogram & aiohttp fallback)."""
        if hasattr(bot, "set_chat_member_tag"):
            try:
                await bot.set_chat_member_tag(chat_id=chat_id, user_id=user_id, tag=tag)
                return True, ""
            except Exception as e:
                return False, str(e)
        url = f"https://api.telegram.org/bot{bot.token}/setChatMemberTag"
        params = {"chat_id": str(chat_id), "user_id": str(user_id), "tag": tag}
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, params=params, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    data = await resp.json()
                    if data.get("ok"):
                        return True, ""
                    return False, str(data.get("description") or "Telegram rejected the tag.")
        except Exception as e:
            return False, str(e)

    # ---------- GREETINGS ENGINE (Welcome / Goodbye / Clean Welcome) ----------
    def _should_fire_greet(self, chat_id: int, user_id: int, kind: str) -> bool:
        now = time.time()
        # Prune stale entries
        if len(self._greet_dedup) > 300:
            self._greet_dedup = {k: v for k, v in self._greet_dedup.items() if now - v < 15}
        key = (chat_id, user_id, kind)
        prev = self._greet_dedup.get(key)
        if prev and (now - prev) < 8:
            return False
        self._greet_dedup[key] = now
        return True

    async def _format_greeting(self, bot: Bot, chat_id: int, chat_title: str, user: User, template: str) -> str:
        try:
            count = await bot.get_chat_member_count(chat_id)
        except Exception:
            count = 0
        first = html.escape(user.first_name or "Member")
        full = html.escape(user.full_name or "Member")
        uname = f"@{html.escape(user.username)}" if user.username else first
        repl = {
            "{first}": first,
            "{fullname}": full,
            "{name}": full,
            "{mention}": _mention(user.id, user.full_name),
            "{user}": _mention(user.id, user.full_name),
            "{username}": uname,
            "{id}": str(user.id),
            "{chat}": html.escape(chat_title or "Group"),
            "{count}": f"{count:,}" if count else "1",
        }
        out = template
        for k, v in repl.items():
            out = out.replace(k, v)
        return out

    async def _send_greeting(
        self, bot: Bot, chat_id: int, chat_title: str, user: User, kind: str, *, is_preview: bool = False
    ) -> None:
        st = await self.db.get_chat_settings(chat_id)
        if not is_preview:
            if kind == "welcome" and not st.get("welcome_enabled"):
                return
            if kind == "goodbye" and not st.get("goodbye_enabled"):
                return

        if kind == "welcome":
            tpl = (st.get("welcome_text") or "").strip() or DEFAULT_WELCOME
            m_type = (st.get("welcome_media_type") or "").strip()
            m_id = (st.get("welcome_media_id") or "").strip()
        else:
            tpl = (st.get("goodbye_text") or "").strip() or DEFAULT_GOODBYE
            m_type = (st.get("goodbye_media_type") or "").strip()
            m_id = (st.get("goodbye_media_id") or "").strip()

        rendered = await self._format_greeting(bot, chat_id, chat_title, user, tpl)
        if is_preview:
            rendered = f"👁 <i>{_sc(f'PREVIEW ({kind.upper()})')}</i>\n{rendered}"

        # Clean previous welcome message if enabled
        if kind == "welcome" and not is_preview and st.get("clean_welcome") and st.get("last_welcome_msg_id"):
            try:
                await bot.delete_message(chat_id, int(st["last_welcome_msg_id"]))
            except Exception:
                pass

        sent: Optional[Message] = None
        try:
            if m_type == "photo" and m_id:
                sent = await bot.send_photo(chat_id, photo=m_id, caption=rendered[:1024], parse_mode="HTML")
            elif m_type == "animation" and m_id:
                sent = await bot.send_animation(chat_id, animation=m_id, caption=rendered[:1024], parse_mode="HTML")
            elif m_type == "video" and m_id:
                sent = await bot.send_video(chat_id, video=m_id, caption=rendered[:1024], parse_mode="HTML")
            elif m_type == "sticker" and m_id:
                await bot.send_sticker(chat_id, sticker=m_id)
                sent = await bot.send_message(chat_id, rendered, parse_mode="HTML", disable_web_page_preview=True)
            else:
                sent = await bot.send_message(chat_id, rendered, parse_mode="HTML", disable_web_page_preview=True)
        except Exception:
            try:
                sent = await bot.send_message(chat_id, re.sub(r"<[^>]+>", "", rendered))
            except Exception:
                sent = None

        if sent and kind == "welcome" and not is_preview:
            await self.db.update_chat_settings(chat_id, last_welcome_msg_id=sent.message_id)

        if sent and is_preview:
            async def _clr(m: Message):
                await asyncio.sleep(15)
                try:
                    await m.delete()
                except Exception:
                    pass
            asyncio.create_task(_clr(sent))

    # ---------- LOCKS ENFORCEMENT ----------
    def _violated_lock(self, message: Message, locks: set[str]) -> Optional[str]:
        if not locks:
            return None
        if "all" in locks:
            return "all"
        if "forwards" in locks and getattr(message, "forward_origin", None) is not None:
            return "forwards"
        if "stickers" in locks and message.sticker is not None:
            return "stickers"
        if "gifs" in locks and message.animation is not None:
            return "gifs"
        if "media" in locks and (message.photo or message.video or message.video_note or message.document):
            return "media"
        if "voice" in locks and (message.voice or message.audio):
            return "voice"
        if "polls" in locks and message.poll is not None:
            return "polls"
        if "contacts" in locks and message.contact is not None:
            return "contacts"
        if "links" in locks:
            ents = list(message.entities or []) + list(message.caption_entities or [])
            if any(e.type in ("url", "text_link") for e in ents):
                return "links"
            txt = (message.text or message.caption or "")
            if LINK_RE.search(txt):
                return "links"
        return None

    # ---------- REPORTS ENGINE (@admin / /report) ----------
    async def _dispatch_report(self, message: Message, bot: Bot, reason: str = "") -> None:
        chat_id = message.chat.id
        st = await self.db.get_chat_settings(chat_id)
        if not st.get("reports_enabled", True):
            return
        if not message.from_user:
            return

        reporter = message.from_user
        target_msg = message.reply_to_message
        target_user = target_msg.from_user if target_msg else None

        if target_user and await self.is_tg_admin(bot, chat_id, target_user.id):
            await self._flash_hint(message, "⚠️ You cannot report a group administrator.")
            return

        # Gather human admins for quiet ping (invisible zero-width mentions so chat stays clean)
        admin_ids: list[int] = []
        try:
            admins = await bot.get_chat_administrators(chat_id)
            for adm in admins:
                if not adm.user.is_bot:
                    admin_ids.append(adm.user.id)
        except Exception:
            pass

        quiet_pings = "".join(f'<a href="tg://user?id={aid}">\u2060</a>' for aid in admin_ids[:15])
        t_uid = target_user.id if target_user else 0
        t_mid = target_msg.message_id if target_msg else message.message_id
        link = _msg_link(chat_id, t_mid, message.chat.username)

        lines = [
            f"🚨 <b>{_sc('REPORT SENT TO ADMINS')}</b>{quiet_pings}",
            "<blockquote>"
            + f"<b>{_sc('Reporter')}:</b> {_mention(reporter.id, reporter.full_name)}\n"
            + (f"<b>{_sc('Reported')}:</b> {_mention(target_user.id, target_user.full_name)} (<code>{target_user.id}</code>)\n" if target_user else "")
            + (f"<b>{_sc('Reason')}:</b> {html.escape(reason.strip())}\n" if reason.strip() else "")
            + "<i>Admins notified quietly — use the quick actions below to resolve.</i>"
            + "</blockquote>",
        ]

        btn_rows: list[list[InlineKeyboardButton]] = []
        if target_user:
            btn_rows.append([
                InlineKeyboardButton(text="🗑 Delete", callback_data=f"srep:del:{t_uid}:{t_mid}"),
                InlineKeyboardButton(text="🔇 Mute 1h", callback_data=f"srep:mute:{t_uid}:{t_mid}"),
                InlineKeyboardButton(text="🔨 Ban", callback_data=f"srep:ban:{t_uid}:{t_mid}"),
            ])
        elif target_msg:
            btn_rows.append([InlineKeyboardButton(text="🗑 Delete Msg", callback_data=f"srep:del:0:{t_mid}")])

        bottom_row: list[InlineKeyboardButton] = []
        if link:
            bottom_row.append(InlineKeyboardButton(text="🔗 Jump to Msg", url=link))
        bottom_row.append(InlineKeyboardButton(text="✅ Dismiss", callback_data=f"srep:ok:{t_uid}:{t_mid}"))
        btn_rows.append(bottom_row)

        kb = InlineKeyboardMarkup(inline_keyboard=btn_rows)
        await message.reply("\n".join(lines), parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

    # ---------- UNIFIED SENTINEL CONTROL STUDIO (/change) ----------
    async def _build_studio_home(self, chat_id: int) -> tuple[str, InlineKeyboardMarkup]:
        saved_cmds = await self.db.list_custom_replies(chat_id)
        custom_cmd_cnt = sum(1 for r in saved_cmds if r.get("text_html") or r.get("sticker_id"))
        word_reacts = await self.db.list_filters(chat_id)
        bl_words = await self.db.list_blacklist_words(chat_id)
        locks = await self.db.get_locks(chat_id)
        st = await self.db.get_chat_settings(chat_id)

        w_dot = "●" if st.get("welcome_enabled") else "○"
        cs_dot = "●" if st.get("clean_service") else "○"
        rep_dot = "●" if st.get("reports_enabled", True) else "○"

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text=f"🎨 Command Replies ({custom_cmd_cnt}/{len(CMD_META)})", callback_data="schange:cmds"),
                InlineKeyboardButton(text=f"⚡ Word Reactions ({len(word_reacts)})", callback_data="sreact:home"),
            ],
            [
                InlineKeyboardButton(text=f"👋 Greetings & Service", callback_data="sgreet:home"),
                InlineKeyboardButton(text=f"🔒 Group Locks ({len(locks)}/{len(LOCK_META)})", callback_data="slock:home"),
            ],
            [
                InlineKeyboardButton(text=f"🚫 Word Blacklist ({len(bl_words)})", callback_data="sbl:home"),
                InlineKeyboardButton(text="⚙️ Reports & Mod", callback_data="smod:home"),
            ],
            [InlineKeyboardButton(text="🚦 Command Switches", callback_data="sdis:tab:member")],
            [InlineKeyboardButton(text="✖️ Close Studio", callback_data="schange:close")],
        ])

        text = (
            f"🎛 <b>{_sc('SENTINEL CONTROL STUDIO')}</b>\n"
            f"<blockquote>"
            f"Manage every reply, greeting, lock, trigger, and moderation toggle from one clean dashboard.\n\n"
            f"• <b>{w_dot}</b> Welcome: <b>{'ON' if st.get('welcome_enabled') else 'OFF'}</b>   "
            f"• <b>{cs_dot}</b> Clean Service: <b>{'ON' if st.get('clean_service') else 'OFF'}</b>\n"
            f"• <b>{rep_dot}</b> Reports: <b>{'ON' if st.get('reports_enabled', True) else 'OFF'}</b>   "
            f"• <b>🔒</b> Active Locks: <b>{len(locks)}</b>"
            f"</blockquote>"
        )
        return text, kb

    async def _build_change_cmds_grid(self, chat_id: int) -> tuple[str, InlineKeyboardMarkup]:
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
        kb_rows.append([
            InlineKeyboardButton(text="🏠 Studio", callback_data="schange:home"),
            InlineKeyboardButton(text="✖️ Close", callback_data="schange:close"),
        ])

        text = (
            f"🎨 <b>{_sc('COMMAND REACTION REPLIES')}</b>\n"
            f"<blockquote>"
            f"Customize text, <b>Premium emojis</b>, and <b>stickers</b> for every moderation command.\n"
            f"• <b>●</b> Customized (<b>{len(customized)}/{len(CMD_META)}</b>)   • <b>○</b> Default"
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
            f"<code>{{duration}}</code> <code>{{warns}}</code> <code>{{limit}}</code> <code>{{chat}}</code>"
            f"</blockquote>"
        )

        rows: list[list[InlineKeyboardButton]] = [
            [
                InlineKeyboardButton(text="✏️ Set Text / Emoji", callback_data=f"schange:settext:{cmd}"),
                InlineKeyboardButton(text="🎭 Set Sticker", callback_data=f"schange:setsticker:{cmd}"),
            ],
            [InlineKeyboardButton(text="👁 Live Preview", callback_data=f"schange:preview:{cmd}")],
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
            InlineKeyboardButton(text="⬅️ Commands", callback_data="schange:cmds"),
            InlineKeyboardButton(text="🏠 Studio", callback_data="schange:home"),
        ])
        return text, InlineKeyboardMarkup(inline_keyboard=rows)

    # ---------- GREETINGS & CLEAN SERVICE STUDIO ----------
    async def _build_greetings_home(self, chat_id: int, notice: str = "") -> tuple[str, InlineKeyboardMarkup]:
        st = await self.db.get_chat_settings(chat_id)
        w_on = bool(st.get("welcome_enabled"))
        cw_on = bool(st.get("clean_welcome", True))
        g_on = bool(st.get("goodbye_enabled"))
        cs_on = bool(st.get("clean_service"))

        w_txt = (st.get("welcome_text") or "").strip() or DEFAULT_WELCOME
        g_txt = (st.get("goodbye_text") or "").strip() or DEFAULT_GOODBYE
        w_media = st.get("welcome_media_type") or ""
        g_media = st.get("goodbye_media_type") or ""

        top = f"✨ <i>{html.escape(notice)}</i>\n\n" if notice else ""
        text = (
            f"{top}"
            f"👋 <b>{_sc('GREETINGS & CLEAN SERVICE')}</b>\n"
            f"<blockquote>"
            f"<b>{_sc('Welcome')}:</b> {'🟢 ON' if w_on else '⚫ OFF'}"
            + (f"  •  Media: <code>{w_media}</code>" if w_media else "") + "\n"
            f"{w_txt[:220]}\n\n"
            f"<b>{_sc('Goodbye')}:</b> {'🟢 ON' if g_on else '⚫ OFF'}"
            + (f"  •  Media: <code>{g_media}</code>" if g_media else "") + "\n"
            f"{g_txt[:180]}"
            f"</blockquote>\n"
            f"<blockquote>"
            f"<b>{_sc('Clean Welcome')}:</b> {'🟢 ON' if cw_on else '⚫ OFF'} (deletes old welcome)\n"
            f"<b>{_sc('Clean Service')}:</b> {'🟢 ON' if cs_on else '⚫ OFF'} (deletes join/leave/pin notices)\n"
            f"<b>{_sc('Variables')}:</b> <code>{{first}}</code> <code>{{fullname}}</code> <code>{{mention}}</code> <code>{{username}}</code> <code>{{chat}}</code> <code>{{count}}</code>"
            f"</blockquote>"
        )

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text=f"{'🟢' if w_on else '⚫'} Welcome: {'ON' if w_on else 'OFF'}", callback_data="sgreet:tw"),
                InlineKeyboardButton(text=f"{'🟢' if cw_on else '⚫'} Clean Welcome", callback_data="sgreet:tcw"),
            ],
            [
                InlineKeyboardButton(text=f"{'🟢' if g_on else '⚫'} Goodbye: {'ON' if g_on else 'OFF'}", callback_data="sgreet:tg"),
                InlineKeyboardButton(text=f"{'🟢' if cs_on else '⚫'} Clean Service", callback_data="sgreet:tcs"),
            ],
            [
                InlineKeyboardButton(text="✏️ Set Welcome", callback_data="sgreet:setw"),
                InlineKeyboardButton(text="✏️ Set Goodbye", callback_data="sgreet:setg"),
            ],
            [
                InlineKeyboardButton(text="👁 Preview Welcome", callback_data="sgreet:prevw"),
                InlineKeyboardButton(text="👁 Preview Goodbye", callback_data="sgreet:prevg"),
            ],
            [
                InlineKeyboardButton(text="♻️ Reset Welcome", callback_data="sgreet:rstw"),
                InlineKeyboardButton(text="♻️ Reset Goodbye", callback_data="sgreet:rstg"),
            ],
            [
                InlineKeyboardButton(text="🏠 Studio", callback_data="schange:home"),
                InlineKeyboardButton(text="✖️ Close", callback_data="schange:close"),
            ],
        ])
        return text, kb

    # ---------- GROUP LOCKS STUDIO ----------
    async def _build_locks_home(self, chat_id: int, notice: str = "") -> tuple[str, InlineKeyboardMarkup]:
        locks = await self.db.get_locks(chat_id)
        rows: list[list[InlineKeyboardButton]] = []
        buf: list[InlineKeyboardButton] = []
        for lkey, licon, llabel in LOCK_META:
            is_on = lkey in locks
            status = "🔒" if is_on else "🔓"
            buf.append(InlineKeyboardButton(text=f"{status} {licon} {llabel}", callback_data=f"slock:t:{lkey}"))
            if len(buf) == 2:
                rows.append(buf)
                buf = []
        if buf:
            rows.append(buf)

        if locks:
            rows.append([InlineKeyboardButton(text="🔓 Unlock Everything", callback_data="slock:clear")])
        rows.append([
            InlineKeyboardButton(text="🏠 Studio", callback_data="schange:home"),
            InlineKeyboardButton(text="✖️ Close", callback_data="schange:close"),
        ])

        active_txt = ", ".join(f"<code>{x}</code>" for x in sorted(locks)) if locks else "<i>None</i>"
        top = f"✨ <i>{html.escape(notice)}</i>\n\n" if notice else ""
        text = (
            f"{top}"
            f"🔒 <b>{_sc('GROUP CONTENT LOCKS')}</b>\n"
            f"<blockquote>"
            f"Tap any item below to lock or unlock it for non-admins (approved members &amp; admins are exempt).\n\n"
            f"<b>{_sc('Active Locks')} ({len(locks)}):</b> {active_txt}"
            f"</blockquote>"
        )
        return text, InlineKeyboardMarkup(inline_keyboard=rows)

    # ---------- REPORTS & MOD SETTINGS STUDIO ----------
    async def _build_mod_home(self, chat_id: int, notice: str = "") -> tuple[str, InlineKeyboardMarkup]:
        st = await self.db.get_chat_settings(chat_id)
        rep_on = bool(st.get("reports_enabled", True))
        ai_on = bool(st.get("ai_mod_enabled", False))
        w_lim = int(st.get("warn_limit", 3))

        top = f"✨ <i>{html.escape(notice)}</i>\n\n" if notice else ""
        text = (
            f"{top}"
            f"⚙️ <b>{_sc('REPORTS & MODERATION SETTINGS')}</b>\n"
            f"<blockquote>"
            f"<b>{_sc('Reports (@admin / /report)')}:</b> {'🟢 ON' if rep_on else '⚫ OFF'}\n"
            f"<b>{_sc('Warn Limit')}:</b> <code>{w_lim}</code> warns → auto-mute 1h\n"
            f"<b>{_sc('AI Abuse Mod')}:</b> {'🟢 ON' if ai_on else '⚫ OFF'} <i>(Owner: /aimod on|off)</i>"
            f"</blockquote>"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"{'🟢' if rep_on else '⚫'} Reports: {'ON' if rep_on else 'OFF'}", callback_data="smod:trep")],
            [
                InlineKeyboardButton(text="➖ Warn Limit", callback_data="smod:wdec"),
                InlineKeyboardButton(text=f"Limit: {w_lim}", callback_data="smod:noop"),
                InlineKeyboardButton(text="➕ Warn Limit", callback_data="smod:winc"),
            ],
            [
                InlineKeyboardButton(text="🏠 Studio", callback_data="schange:home"),
                InlineKeyboardButton(text="✖️ Close", callback_data="schange:close"),
            ],
        ])
        return text, kb

    # ---------- WORD REACTION STUDIO ----------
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
            InlineKeyboardButton(text="🏠 Studio", callback_data="schange:home"),
            InlineKeyboardButton(text="✖️ Close", callback_data="sreact:close"),
        ])

        top_notice = f"✨ <i>{html.escape(notice)}</i>\n\n" if notice else ""
        text = (
            f"{top_notice}"
            f"⚡ <b>{_sc('WORD REACTION STUDIO')}</b>\n"
            f"<blockquote>"
            f"Auto-react to any trigger word (like <code>soon</code>) with an <b>emoji reaction</b>, "
            f"<b>custom text / Premium emoji reply</b>, or <b>sticker</b>.\n\n"
            f"• Active triggers: <b>{len(rows)}</b>"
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
            f"<blockquote><b>{_sc('Placeholders')}:</b> <code>{{user}}</code> <code>{{name}}</code> <code>{{chat}}</code></blockquote>"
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
            InlineKeyboardButton(text="🏠 Studio", callback_data="schange:home"),
        ])
        return text, InlineKeyboardMarkup(inline_keyboard=rows)

    # ---------- WORD BLACKLIST STUDIO ----------
    async def _build_blacklist_home(self, chat_id: int, notice: str = "") -> tuple[str, InlineKeyboardMarkup]:
        words = await self.db.list_blacklist_words(chat_id)
        st = await self.db.get_chat_settings(chat_id)
        mode = st.get("blacklist_mode", "delete")

        kb_rows: list[list[InlineKeyboardButton]] = []
        mode_row = [
            InlineKeyboardButton(text=("✓ " if k == mode else "") + lbl, callback_data=f"sbl:mode:{k}")
            for k, lbl in (("delete", "Delete"), ("warn", "Warn"), ("mute", "Mute"), ("ban", "Ban"))
        ]
        kb_rows.append(mode_row)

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
            InlineKeyboardButton(text="🏠 Studio", callback_data="schange:home"),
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
                elif kind == "greet":
                    text, kb = await self._build_greetings_home(chat_id, notice="Cancelled.")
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

        # --- KIND 3: Greetings (Welcome / Goodbye text + optional media/sticker) ---
        if kind == "greet":
            m_type, m_id = _extract_media(message)
            body_html = (message.html_text or "").strip()
            if not body_html and not m_id:
                await self._flash_hint(message, "Send a text message, photo/GIF/video with caption, or sticker.")
                return True
            if mode == "welcome":
                await self.db.update_chat_settings(
                    chat_id,
                    welcome_enabled=True,
                    welcome_text=body_html or DEFAULT_WELCOME,
                    welcome_media_type=m_type,
                    welcome_media_id=m_id,
                )
                notice = "Welcome message saved & turned ON!"
            else:
                await self.db.update_chat_settings(
                    chat_id,
                    goodbye_enabled=True,
                    goodbye_text=body_html or DEFAULT_GOODBYE,
                    goodbye_media_type=m_type,
                    goodbye_media_id=m_id,
                )
                notice = "Goodbye message saved & turned ON!"
            self._pending_input.pop(pending_key, None)
            try:
                await message.delete()
            except Exception:
                pass
            text, kb = await self._build_greetings_home(chat_id, notice=notice)
            await self._safe_edit_panel(bot, chat_id, panel_id, text, kb)
            return True

        # --- KIND 4: Word Blacklist ---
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

    # ---------- CUSTOM REPLY ENGINE ----------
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
        has_dur_var = "{duration}" in template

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

        if duration and not has_dur_var:
            rendered = f"{rendered} ({html.escape(duration)})" if rendered else html.escape(duration)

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
        update_command_context(
            user_id=target_id or 0,
            first_name=(target_name or "Member").split()[0],
            full_name=target_name or "Member",
            reason=reason or "",
            duration=duration or "",
            warns=warns,
            limit=limit,
        )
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

        # 0. Active Studio capture session
        pending = self._pending_input.get(pending_key)
        if pending:
            if time.time() > pending["expires"]:
                self._pending_input.pop(pending_key, None)
            elif await self._handle_pending_input(message, bot, pending_key, pending):
                return True

        text = (message.text or message.caption or "").strip()

        # 1. Federation Ban enforcement
        is_adm = await self.is_tg_admin(bot, chat_id, uid)
        if not is_adm:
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

        # 2. Content Locks (applies to non-admins & non-approved users, even for non-text media!)
        exempt = is_adm or await self.db.is_approved(chat_id, uid)
        if not exempt:
            locks = await self.db.get_locks(chat_id)
            hit = self._violated_lock(message, locks)
            if hit:
                try:
                    await message.delete()
                except Exception:
                    pass
                return True

        if not text or text.startswith("/"):
            return False

        # 3. @admin / @admins quiet report trigger
        if ADMIN_REPORT_RE.search(text):
            reason = ADMIN_REPORT_RE.sub("", text).strip(" :,-")
            await self._dispatch_report(message, bot, reason=reason)
            return False

        # 4. Word Blacklist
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

        # 5. Custom Word Triggers: Message Emoji Reactions + Sticker Replies + Text Replies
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

    # ---------- REGISTER COMMANDS & CALLBACKS ----------
    def _register(self) -> None:
        r = self.router
        grp = F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP})

        # ===== MEMBER JOIN / LEAVE & SERVICE CLEANUP =====
        @r.chat_member()
        async def on_chat_member_update(event: ChatMemberUpdated, bot: Bot):
            old_s = event.old_chat_member.status
            new_s = event.new_chat_member.status
            u = event.new_chat_member.user
            chat_id = event.chat.id

            # Joined group
            if old_s in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED) and new_s == ChatMemberStatus.MEMBER:
                fban = await self.db.get_fban(u.id)
                if fban:
                    try:
                        await bot.ban_chat_member(chat_id, u.id)
                        await bot.send_message(
                            chat_id,
                            f"🚫 Auto-banned fed-banned user <b>{html.escape(u.full_name)}</b>.\nReason: {html.escape(fban['reason'])}",
                            parse_mode="HTML",
                        )
                    except Exception:
                        pass
                    return

                if u.is_bot and u.id != bot.id:
                    locks = await self.db.get_locks(chat_id)
                    adder_id = event.from_user.id if event.from_user else 0
                    if "bots" in locks and (not adder_id or not await self.is_tg_admin(bot, chat_id, adder_id)):
                        try:
                            await bot.ban_chat_member(chat_id, u.id)
                            await bot.unban_chat_member(chat_id, u.id)
                        except Exception:
                            pass
                        return

                if not u.is_bot and self._should_fire_greet(chat_id, u.id, "welcome"):
                    await self._send_greeting(bot, chat_id, event.chat.title or "Group", u, "welcome")
                return

            # Left group (voluntary leave; ignore bans/kicks)
            if old_s in (ChatMemberStatus.MEMBER, ChatMemberStatus.RESTRICTED) and new_s == ChatMemberStatus.LEFT:
                if not u.is_bot and self._should_fire_greet(chat_id, u.id, "goodbye"):
                    await self._send_greeting(bot, chat_id, event.chat.title or "Group", u, "goodbye")

        @r.message(
            grp,
            F.new_chat_members
            | F.left_chat_member
            | F.pinned_message
            | F.new_chat_title
            | F.new_chat_photo
            | F.delete_chat_photo
            | F.group_chat_created
            | F.supergroup_chat_created
            | F.video_chat_started
            | F.video_chat_ended
            | F.video_chat_scheduled
            | F.video_chat_participants_invited
            | F.forum_topic_created
            | F.forum_topic_closed
            | F.forum_topic_reopened
            | F.forum_topic_edited
            | F.message_auto_delete_timer_changed,
        )
        async def on_service_message(message: Message, bot: Bot):
            chat_id = message.chat.id
            st = await self.db.get_chat_settings(chat_id)

            if message.new_chat_members:
                locks = await self.db.get_locks(chat_id)
                adder_is_admin = bool(message.from_user and await self.is_tg_admin(bot, chat_id, message.from_user.id))
                for u in message.new_chat_members:
                    if u.id == bot.id:
                        continue
                    fban = await self.db.get_fban(u.id)
                    if fban:
                        try:
                            await bot.ban_chat_member(chat_id, u.id)
                        except Exception:
                            pass
                        continue
                    if u.is_bot and "bots" in locks and not adder_is_admin:
                        try:
                            await bot.ban_chat_member(chat_id, u.id)
                            await bot.unban_chat_member(chat_id, u.id)
                        except Exception:
                            pass
                        continue
                    if not u.is_bot and self._should_fire_greet(chat_id, u.id, "welcome"):
                        await self._send_greeting(bot, chat_id, message.chat.title or "Group", u, "welcome")

            if message.left_chat_member and not message.left_chat_member.is_bot:
                u = message.left_chat_member
                if self._should_fire_greet(chat_id, u.id, "goodbye"):
                    await self._send_greeting(bot, chat_id, message.chat.title or "Group", u, "goodbye")

            if st.get("clean_service"):
                try:
                    await message.delete()
                except Exception:
                    pass

        # ===== GREETINGS & CLEAN SERVICE COMMANDS =====
        @r.message(Command("welcome"), grp)
        async def cmd_welcome(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split()
            if len(parts) >= 2 and parts[1].lower() in ("on", "yes", "off", "no"):
                en = parts[1].lower() in ("on", "yes")
                await self.db.update_chat_settings(message.chat.id, welcome_enabled=en)
                text, kb = await self._build_greetings_home(message.chat.id, notice=f"Welcome turned {'ON' if en else 'OFF'}.")
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return
            text, kb = await self._build_greetings_home(message.chat.id)
            await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

        @r.message(Command("setwelcome"), grp)
        async def cmd_setwelcome(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            raw_html = message.html_text or ""
            inline_html = re.sub(r"^/setwelcome(?:@\w+)?\s*", "", raw_html, count=1, flags=re.IGNORECASE).strip()
            m_type, m_id = "", ""
            if message.reply_to_message:
                m_type, m_id = _extract_media(message.reply_to_message)
                if not inline_html:
                    inline_html = (message.reply_to_message.html_text or "").strip()

            if not inline_html and not m_id:
                text, kb = await self._build_greetings_home(
                    message.chat.id, notice="Tap ✏️ Set Welcome or use /setwelcome <text>."
                )
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            await self.db.update_chat_settings(
                message.chat.id,
                welcome_enabled=True,
                welcome_text=inline_html or DEFAULT_WELCOME,
                welcome_media_type=m_type,
                welcome_media_id=m_id,
            )
            text, kb = await self._build_greetings_home(message.chat.id, notice="Welcome message saved & enabled!")
            await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

        @r.message(Command("goodbye"), grp)
        async def cmd_goodbye(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split()
            if len(parts) >= 2 and parts[1].lower() in ("on", "yes", "off", "no"):
                en = parts[1].lower() in ("on", "yes")
                await self.db.update_chat_settings(message.chat.id, goodbye_enabled=en)
                text, kb = await self._build_greetings_home(message.chat.id, notice=f"Goodbye turned {'ON' if en else 'OFF'}.")
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return
            text, kb = await self._build_greetings_home(message.chat.id)
            await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

        @r.message(Command("setgoodbye"), grp)
        async def cmd_setgoodbye(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            raw_html = message.html_text or ""
            inline_html = re.sub(r"^/setgoodbye(?:@\w+)?\s*", "", raw_html, count=1, flags=re.IGNORECASE).strip()
            m_type, m_id = "", ""
            if message.reply_to_message:
                m_type, m_id = _extract_media(message.reply_to_message)
                if not inline_html:
                    inline_html = (message.reply_to_message.html_text or "").strip()

            if not inline_html and not m_id:
                text, kb = await self._build_greetings_home(
                    message.chat.id, notice="Tap ✏️ Set Goodbye or use /setgoodbye <text>."
                )
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            await self.db.update_chat_settings(
                message.chat.id,
                goodbye_enabled=True,
                goodbye_text=inline_html or DEFAULT_GOODBYE,
                goodbye_media_type=m_type,
                goodbye_media_id=m_id,
            )
            text, kb = await self._build_greetings_home(message.chat.id, notice="Goodbye message saved & enabled!")
            await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

        @r.message(Command("cleanwelcome"), grp)
        async def cmd_cleanwelcome(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split()
            if len(parts) >= 2 and parts[1].lower() in ("on", "yes", "off", "no"):
                en = parts[1].lower() in ("on", "yes")
                await self.db.update_chat_settings(message.chat.id, clean_welcome=en)
                text, kb = await self._build_greetings_home(message.chat.id, notice=f"Clean Welcome turned {'ON' if en else 'OFF'}.")
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return
            text, kb = await self._build_greetings_home(message.chat.id)
            await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

        @r.message(Command("cleanservice"), grp)
        async def cmd_cleanservice(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split()
            if len(parts) >= 2 and parts[1].lower() in ("on", "yes", "off", "no"):
                en = parts[1].lower() in ("on", "yes")
                await self.db.update_chat_settings(message.chat.id, clean_service=en)
                text, kb = await self._build_greetings_home(message.chat.id, notice=f"Clean Service turned {'ON' if en else 'OFF'}.")
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return
            text, kb = await self._build_greetings_home(message.chat.id)
            await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

        @r.callback_query(F.data.startswith("sgreet:"))
        async def cb_greetings_studio(callback: CallbackQuery, bot: Bot):
            if not callback.message or not callback.from_user:
                return
            chat_id = callback.message.chat.id
            uid = callback.from_user.id
            if not await self.is_approved_admin(bot, chat_id, uid):
                await callback.answer("Admins only.", show_alert=True)
                return

            act = callback.data.split(":", 1)[1]
            st = await self.db.get_chat_settings(chat_id)

            if act == "home":
                self._pending_input.pop((chat_id, uid), None)
                text, kb = await self._build_greetings_home(chat_id)
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer()
                return

            if act == "tw":
                nv = not bool(st.get("welcome_enabled"))
                await self.db.update_chat_settings(chat_id, welcome_enabled=nv)
                text, kb = await self._build_greetings_home(chat_id, notice=f"Welcome {'ON' if nv else 'OFF'}.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer(f"Welcome {'ON' if nv else 'OFF'}")
                return

            if act == "tcw":
                nv = not bool(st.get("clean_welcome", True))
                await self.db.update_chat_settings(chat_id, clean_welcome=nv)
                text, kb = await self._build_greetings_home(chat_id, notice=f"Clean Welcome {'ON' if nv else 'OFF'}.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer(f"Clean Welcome {'ON' if nv else 'OFF'}")
                return

            if act == "tg":
                nv = not bool(st.get("goodbye_enabled"))
                await self.db.update_chat_settings(chat_id, goodbye_enabled=nv)
                text, kb = await self._build_greetings_home(chat_id, notice=f"Goodbye {'ON' if nv else 'OFF'}.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer(f"Goodbye {'ON' if nv else 'OFF'}")
                return

            if act == "tcs":
                nv = not bool(st.get("clean_service"))
                await self.db.update_chat_settings(chat_id, clean_service=nv)
                text, kb = await self._build_greetings_home(chat_id, notice=f"Clean Service {'ON' if nv else 'OFF'}.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer(f"Clean Service {'ON' if nv else 'OFF'}")
                return

            if act in ("setw", "setg"):
                mode = "welcome" if act == "setw" else "goodbye"
                self._pending_input[(chat_id, uid)] = {
                    "kind": "greet",
                    "mode": mode,
                    "target": "",
                    "panel_msg_id": callback.message.message_id,
                    "expires": time.time() + 120,
                }
                prompt = (
                    f"✏️ <b>{_sc(f'SEND NEW {mode.upper()} MESSAGE')}</b>\n"
                    f"<blockquote>"
                    f"Send text (with bold, italics, <b>Premium emojis</b>), a <b>photo / GIF / video</b> with caption, or a <b>sticker</b>.\n\n"
                    f"<b>Variables:</b> <code>{{first}}</code> <code>{{fullname}}</code> <code>{{mention}}</code> "
                    f"<code>{{username}}</code> <code>{{chat}}</code> <code>{{count}}</code>\n"
                    f"<i>Expires in 2 minutes. Send /cancel or tap Cancel below to abort.</i>"
                    f"</blockquote>"
                )
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✖️ Cancel", callback_data="sgreet:home")]])
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, prompt, kb)
                await callback.answer(f"Send your {mode} message now!")
                return

            if act in ("prevw", "prevg"):
                kind = "welcome" if act == "prevw" else "goodbye"
                await self._send_greeting(
                    bot, chat_id, callback.message.chat.title or "Group", callback.from_user, kind, is_preview=True
                )
                await callback.answer("Preview sent (auto-clears in 15s)!")
                return

            if act == "rstw":
                await self.db.update_chat_settings(chat_id, welcome_text="", welcome_media_type="", welcome_media_id="")
                text, kb = await self._build_greetings_home(chat_id, notice="Welcome reset to default.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer("Welcome reset.")
                return

            if act == "rstg":
                await self.db.update_chat_settings(chat_id, goodbye_text="", goodbye_media_type="", goodbye_media_id="")
                text, kb = await self._build_greetings_home(chat_id, notice="Goodbye reset to default.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer("Goodbye reset.")
                return

        # ===== CONTENT LOCKS (/lock, /unlock, /locks) =====
        @r.message(Command("locks"), grp)
        async def cmd_locks(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            text, kb = await self._build_locks_home(message.chat.id)
            await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

        @r.message(Command("lock", "unlock"), grp)
        async def cmd_lock_unlock(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split()
            locking = parts[0].lower().startswith("/lock")
            if len(parts) < 2:
                text, kb = await self._build_locks_home(message.chat.id)
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            targets = [p.lower().strip(",") for p in parts[1:]]
            valid = [t for t in targets if t in VALID_LOCK_TYPES]
            if not valid:
                opts = ", ".join(f"<code>{k}</code>" for k in sorted(VALID_LOCK_TYPES))
                await message.reply(f"Valid lock types: {opts}", parse_mode="HTML")
                return

            for t in valid:
                await self.db.set_lock(message.chat.id, t, locking, updated_by=message.from_user.id)
            verb = "Locked" if locking else "Unlocked"
            text, kb = await self._build_locks_home(message.chat.id, notice=f"{verb}: {', '.join(valid)}")
            await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

        @r.callback_query(F.data.startswith("slock:"))
        async def cb_locks_studio(callback: CallbackQuery, bot: Bot):
            if not callback.message or not callback.from_user:
                return
            chat_id = callback.message.chat.id
            uid = callback.from_user.id
            if not await self.is_approved_admin(bot, chat_id, uid):
                await callback.answer("Admins only.", show_alert=True)
                return

            parts = callback.data.split(":")
            act = parts[1] if len(parts) > 1 else ""
            if act == "home":
                text, kb = await self._build_locks_home(chat_id)
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer()
                return
            if act == "clear":
                await self.db.clear_locks(chat_id)
                text, kb = await self._build_locks_home(chat_id, notice="Unlocked everything.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer("All unlocked.")
                return
            if act == "t" and len(parts) == 3 and parts[2] in VALID_LOCK_TYPES:
                lt = parts[2]
                cur = await self.db.get_locks(chat_id)
                new_state = lt not in cur
                await self.db.set_lock(chat_id, lt, new_state, updated_by=uid)
                text, kb = await self._build_locks_home(
                    chat_id, notice=f"{'Locked' if new_state else 'Unlocked'} {lt}."
                )
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer(f"{'🔒 Locked' if new_state else '🔓 Unlocked'} {lt}")
                return

        # ===== REPORTS (/report, /reports, & Quick Action Buttons) =====
        @r.message(Command("report"), grp)
        async def cmd_report(message: Message, bot: Bot):
            parts = (message.text or "").split(maxsplit=1)
            reason = parts[1].strip() if len(parts) > 1 else ""
            await self._dispatch_report(message, bot, reason=reason)

        @r.message(Command("reports"), grp)
        async def cmd_reports_toggle(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split()
            if len(parts) >= 2 and parts[1].lower() in ("on", "off"):
                en = parts[1].lower() == "on"
                await self.db.update_chat_settings(message.chat.id, reports_enabled=en)
                text, kb = await self._build_mod_home(message.chat.id, notice=f"Reports turned {'ON' if en else 'OFF'}.")
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return
            text, kb = await self._build_mod_home(message.chat.id)
            await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

        @r.callback_query(F.data.startswith("srep:"))
        async def cb_report_action(callback: CallbackQuery, bot: Bot):
            if not callback.message or not callback.from_user:
                return
            chat_id = callback.message.chat.id
            uid = callback.from_user.id
            if not (await self.is_approved_admin(bot, chat_id, uid) or await self.is_tg_admin(bot, chat_id, uid)):
                await callback.answer("Only group admins can resolve reports.", show_alert=True)
                return

            parts = callback.data.split(":")
            if len(parts) != 4:
                await callback.answer()
                return
            act, t_uid, t_mid = parts[1], int(parts[2]), int(parts[3])
            admin_mention = _mention(uid, callback.from_user.full_name)
            outcome = "Dismissed"

            if act == "del":
                if t_mid:
                    try:
                        await bot.delete_message(chat_id, t_mid)
                    except Exception:
                        pass
                outcome = "🗑 Reported message deleted"
            elif act == "mute" and t_uid:
                if t_mid:
                    try:
                        await bot.delete_message(chat_id, t_mid)
                    except Exception:
                        pass
                try:
                    await bot.restrict_chat_member(
                        chat_id, t_uid,
                        permissions=ChatPermissions(can_send_messages=False),
                        until_date=datetime.now(timezone.utc) + timedelta(hours=1),
                    )
                    outcome = f"🔇 Deleted & muted user (<code>{t_uid}</code>) for 1h"
                except Exception as e:
                    await callback.answer(f"Mute failed: {e}", show_alert=True)
                    return
            elif act == "ban" and t_uid:
                if t_mid:
                    try:
                        await bot.delete_message(chat_id, t_mid)
                    except Exception:
                        pass
                try:
                    await bot.ban_chat_member(chat_id, t_uid)
                    outcome = f"🔨 Deleted & banned user (<code>{t_uid}</code>)"
                except Exception as e:
                    await callback.answer(f"Ban failed: {e}", show_alert=True)
                    return
            elif act == "ok":
                outcome = "✅ Report dismissed"

            resolved_text = (
                f"✅ <b>{_sc('REPORT RESOLVED')}</b>\n"
                f"<blockquote><b>{_sc('Action')}:</b> {outcome}\n"
                f"<b>{_sc('By')}:</b> {admin_mention}</blockquote>"
            )
            try:
                await callback.message.edit_text(resolved_text, parse_mode="HTML", reply_markup=None)
            except Exception:
                pass
            await callback.answer("Resolved!")

        @r.callback_query(F.data.in_({"smod:home", "smod:trep", "smod:winc", "smod:wdec", "smod:noop"}))
        async def cb_mod_studio(callback: CallbackQuery, bot: Bot):
            if not callback.message or not callback.from_user:
                return
            chat_id = callback.message.chat.id
            uid = callback.from_user.id
            if not await self.is_approved_admin(bot, chat_id, uid):
                await callback.answer("Admins only.", show_alert=True)
                return

            act = callback.data.split(":", 1)[1]
            st = await self.db.get_chat_settings(chat_id)
            if act == "home":
                text, kb = await self._build_mod_home(chat_id)
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer()
                return
            if act == "trep":
                nv = not bool(st.get("reports_enabled", True))
                await self.db.update_chat_settings(chat_id, reports_enabled=nv)
                text, kb = await self._build_mod_home(chat_id, notice=f"Reports turned {'ON' if nv else 'OFF'}.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer(f"Reports {'ON' if nv else 'OFF'}")
                return
            if act in ("winc", "wdec"):
                cur = int(st.get("warn_limit", 3))
                nxt = min(10, cur + 1) if act == "winc" else max(1, cur - 1)
                await self.db.update_chat_settings(chat_id, warn_limit=nxt)
                text, kb = await self._build_mod_home(chat_id, notice=f"Warn limit set to {nxt}.")
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer(f"Warn limit: {nxt}")
                return
            await callback.answer()

        # ===== PINS (/pin, /unpin, /unpinall) =====
        @r.message(Command("pin"), grp)
        async def cmd_pin(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            if not message.reply_to_message:
                await message.reply("Reply to a message with <code>/pin</code> (or <code>/pin loud</code> to notify members).", parse_mode="HTML")
                return
            parts = (message.text or "").split()
            loud = len(parts) > 1 and parts[1].lower() in ("loud", "notify", "violent")
            try:
                await bot.pin_chat_message(
                    message.chat.id, message.reply_to_message.message_id, disable_notification=not loud
                )
                link = _msg_link(message.chat.id, message.reply_to_message.message_id, message.chat.username)
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📌 View Pinned Message", url=link)]]) if link else None
                await message.reply(
                    f"📌 <b>Message pinned</b> ({'with notification' if loud else 'silently'}).",
                    parse_mode="HTML",
                    reply_markup=kb,
                )
            except Exception as e:
                await message.reply(f"Failed to pin: {e}")

        @r.message(Command("unpin"), grp)
        async def cmd_unpin(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            try:
                if message.reply_to_message:
                    await bot.unpin_chat_message(message.chat.id, message_id=message.reply_to_message.message_id)
                else:
                    await bot.unpin_chat_message(message.chat.id)
                await message.reply("📌 <b>Message unpinned.</b>", parse_mode="HTML")
            except Exception as e:
                await message.reply(f"Failed to unpin: {e}")

        @r.message(Command("unpinall"), grp)
        async def cmd_unpinall(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Yes, Unpin All", callback_data="spin:unpinall:yes"),
                InlineKeyboardButton(text="✖️ Cancel", callback_data="spin:unpinall:no"),
            ]])
            await message.reply("⚠️ Unpin <b>every</b> pinned message in this group?", parse_mode="HTML", reply_markup=kb)

        @r.callback_query(F.data.startswith("spin:unpinall:"))
        async def cb_unpinall(callback: CallbackQuery, bot: Bot):
            if not callback.message or not callback.from_user:
                return
            chat_id = callback.message.chat.id
            if not await self.is_approved_admin(bot, chat_id, callback.from_user.id):
                await callback.answer("Admins only.", show_alert=True)
                return
            choice = callback.data.split(":")[-1]
            if choice == "no":
                try:
                    await callback.message.edit_text("Cancelled.", reply_markup=None)
                except Exception:
                    pass
                await callback.answer()
                return
            try:
                await bot.unpin_all_chat_messages(chat_id)
                await callback.message.edit_text("📌 <b>All pinned messages cleared.</b>", parse_mode="HTML", reply_markup=None)
                await callback.answer("Unpinned all!")
            except Exception as e:
                await callback.answer(f"Failed: {e}", show_alert=True)

        # ===== STAFF TOOLS (/promote, /demote, /adminlist, /settag) =====
        @r.message(Command("promote"), grp)
        async def cmd_promote(message: Message, bot: Bot):
            if not message.from_user or not await self.can_promote(bot, message.chat.id, message.from_user.id):
                await message.reply("You need the <b>Add new admins</b> permission (or group ownership) to use /promote.", parse_mode="HTML")
                return
            uid, name, title = await self._extract_target(message)
            if not uid:
                await message.reply("Reply to a member (or pass ID/@username): <code>/promote [custom title]</code>", parse_mode="HTML")
                return
            try:
                await bot.promote_chat_member(
                    message.chat.id,
                    uid,
                    can_manage_chat=True,
                    can_delete_messages=True,
                    can_restrict_members=True,
                    can_invite_users=True,
                    can_pin_messages=True,
                    can_manage_video_chats=True,
                )
                clean_title = title.strip()[:16] if title else ""
                if clean_title:
                    try:
                        await bot.set_chat_administrator_custom_title(message.chat.id, uid, clean_title)
                    except Exception:
                        pass
                await message.reply(
                    f"👑 <b>Promoted</b> {_mention(uid, name)}"
                    + (f" as <code>{html.escape(clean_title)}</code>" if clean_title else ""),
                    parse_mode="HTML",
                )
            except Exception as e:
                await message.reply(f"Failed to promote (make sure Sentinel has <b>Add new admins</b> right): {e}", parse_mode="HTML")

        @r.message(Command("demote"), grp)
        async def cmd_demote(message: Message, bot: Bot):
            if not message.from_user or not await self.can_promote(bot, message.chat.id, message.from_user.id):
                await message.reply("You need the <b>Add new admins</b> permission (or group ownership) to use /demote.", parse_mode="HTML")
                return
            uid, name, _ = await self._extract_target(message)
            if not uid:
                await message.reply("Reply to an admin (or pass ID/@username): <code>/demote</code>", parse_mode="HTML")
                return
            try:
                await bot.promote_chat_member(
                    message.chat.id,
                    uid,
                    is_anonymous=False,
                    can_manage_chat=False,
                    can_delete_messages=False,
                    can_manage_video_chats=False,
                    can_restrict_members=False,
                    can_promote_members=False,
                    can_change_info=False,
                    can_invite_users=False,
                    can_pin_messages=False,
                    can_manage_topics=False,
                )
                await message.reply(f"⬇️ <b>Demoted</b> {_mention(uid, name)} to regular member.", parse_mode="HTML")
            except Exception as e:
                await message.reply(f"Failed to demote (Telegram only lets bots demote admins they promoted): {e}")

        @r.message(Command("adminlist", "admins", "staff"), grp)
        async def cmd_adminlist(message: Message, bot: Bot):
            chat_id = message.chat.id
            try:
                admins = await bot.get_chat_administrators(chat_id)
            except Exception as e:
                await message.reply(f"Could not fetch admin list: {e}")
                return

            owners: list[str] = []
            human_admins: list[str] = []
            bot_admins: list[str] = []

            for m in admins:
                u = m.user
                ct = getattr(m, "custom_title", "") or ""
                badge = f" — <code>{html.escape(ct)}</code>" if ct else ""
                if m.status == ChatMemberStatus.CREATOR:
                    owners.append(f"👑 {_mention(u.id, u.full_name)}{badge}")
                elif u.is_bot:
                    bot_admins.append(f"🤖 {html.escape(u.full_name)}")
                else:
                    human_admins.append(f"🛡 {_mention(u.id, u.full_name)}{badge}")

            rose_mods = await self.db.list_rose_admins(chat_id)
            sections = [f"👑 <b>{_sc('GROUP STAFF ROSTER')}</b>"]
            if owners:
                sections.append(f"<blockquote><b>{_sc('Owner')}</b>\n" + "\n".join(owners) + "</blockquote>")
            if human_admins:
                sections.append(f"<blockquote><b>{_sc('Administrators')} ({len(human_admins)})</b>\n" + "\n".join(human_admins) + "</blockquote>")
            if rose_mods:
                mod_lines = "\n".join(f"⚡ <b>{html.escape(x['display_name'])}</b>" for x in rose_mods)
                sections.append(f"<blockquote><b>{_sc('Sentinel Approved Mods')} ({len(rose_mods)})</b>\n{mod_lines}</blockquote>")
            if bot_admins:
                sections.append(f"<blockquote><b>{_sc('Bots')} ({len(bot_admins)})</b>\n" + ", ".join(bot_admins) + "</blockquote>")

            await message.reply("\n".join(sections), parse_mode="HTML", disable_web_page_preview=True)

        @r.message(Command("settag"), grp)
        async def cmd_settag(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, raw_tag = await self._extract_target(message)
            if not uid:
                await message.reply(
                    "Reply to a member (or pass ID/@username): <code>/settag VIP</code>\n"
                    "Use <code>/settag clear</code> to remove a tag (max 16 chars, no emoji).",
                    parse_mode="HTML",
                )
                return

            tag = "" if raw_tag.strip().lower() in ("", "clear", "none", "remove") else raw_tag.strip()
            if len(tag) > 16:
                await message.reply("⚠️ Tags must be <b>16 characters or fewer</b> (no emoji).", parse_mode="HTML")
                return

            # 1. Unlock manual override and hand member back to Framed / Sleek auto-tags
            if tag.lower() in ("auto", "unlock"):
                ok, err = await self._set_member_tag_api(bot, message.chat.id, uid, "")
                if ok:
                    await self.db.set_member_tag_state(message.chat.id, uid, name, "", locked=False)
                    new_tag = await sync_auto_tag(bot, self.db, message.chat.id, uid, force=True)
                    msg = f"🏷 Unlocked manual tag for <b>{html.escape(name)}</b>."
                    if new_tag:
                        msg += f" Auto-tag applied: <code>{html.escape(new_tag)}</code>"
                    await message.reply(msg, parse_mode="HTML")
                else:
                    await message.reply(f"❌ Failed to clear tag: <code>{html.escape(err)}</code>", parse_mode="HTML")
                return

            try:
                cm = await bot.get_chat_member(message.chat.id, uid)
            except Exception as e:
                await message.reply(f"Could not find user in this group: {e}")
                return

            if cm.status == ChatMemberStatus.CREATOR:
                await message.reply("⚠️ Telegram does not allow bots to edit the group owner's title.")
                return

            if cm.status == ChatMemberStatus.ADMINISTRATOR:
                try:
                    await bot.set_chat_administrator_custom_title(message.chat.id, uid, tag)
                    msg = f"🏷 Cleared admin title for {_mention(uid, name)}." if not tag else f"🏷 Set admin title for {_mention(uid, name)} → <code>{html.escape(tag)}</code>"
                    await message.reply(msg, parse_mode="HTML")
                except Exception as e:
                    await message.reply(f"Failed to set admin title (bot can only edit titles of admins it promoted): {e}")
                return

            ok, err = await self._set_member_tag_api(bot, message.chat.id, uid, tag)
            if ok:
                # 2. Save manual tag lock state so auto-tags respect manual overrides
                await self.db.set_member_tag_state(message.chat.id, uid, name, tag, locked=bool(tag))
                msg = f"🏷 Removed tag for {_mention(uid, name)}." if not tag else f"🏷 Tagged {_mention(uid, name)} → <code>{html.escape(tag)}</code>"
                await message.reply(msg, parse_mode="HTML")
            else:
                hint = ""
                if "right" in err.lower() or "forbidden" in err.lower():
                    hint = "\n<i>Enable the <b>Manage Tags</b> admin right for Sentinel in Group Settings → Administrators.</i>"
                elif "tag_invalid" in err.lower():
                    hint = "\n<i>Telegram member tags must be 0–16 characters with no emoji.</i>"
                await message.reply(f"❌ Failed to set tag: <code>{html.escape(err)}</code>{hint}", parse_mode="HTML")
                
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
                await callback.answer("Admins only.", show_alert=True)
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
                    f"Send the trigger word or short phrase in this chat now (e.g. <code>soon</code>).\n"
                    f"<i>Expires in 2 minutes. Send /cancel or tap Cancel below to abort.</i>"
                    f"</blockquote>"
                )
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✖️ Cancel", callback_data="sreact:home")]])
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
                        f"<blockquote>Send a single <b>emoji</b> (standard or Premium enabled in this group).</blockquote>"
                    )
                elif mode == "sticker":
                    prompt = (
                        f"🎭 <b>{_sc('SEND STICKER REPLY')}</b> for <code>{html.escape(trig)}</code>\n"
                        f"<blockquote>Send any <b>sticker</b> (static, animated, video, or Premium) now.</blockquote>"
                    )
                else:
                    prompt = (
                        f"✏️ <b>{_sc('SEND REPLY TEXT')}</b> for <code>{html.escape(trig)}</code>\n"
                        f"<blockquote>Send your reply message (bold, italics, and <b>Premium emojis</b> preserved).\n"
                        f"<b>Placeholders:</b> <code>{{user}}</code> <code>{{name}}</code> <code>{{chat}}</code></blockquote>"
                    )
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✖️ Cancel", callback_data=f"sreact:ed:{trig}")]])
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
                await callback.answer("Admins only.", show_alert=True)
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
                    f"<blockquote>Send the word or phrase to blacklist (separate multiple with commas).\n"
                    f"<i>Expires in 2 minutes. Send /cancel or tap Cancel below to abort.</i></blockquote>"
                )
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✖️ Cancel", callback_data="sbl:home")]])
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, prompt, kb)
                await callback.answer("Send word(s) to block now!")
                return

        # ===== @TGDNAbot-STYLE /info =====
        @r.message(Command("info", "id", "whois"), grp)
        async def cmd_info(message: Message, bot: Bot):
            chat_id = message.chat.id
            uid, tg_user, err_msg = await self._resolve_info_target(message, bot)
            if err_msg or not uid:
                await message.reply(err_msg or "User not found.", parse_mode="HTML")
                return

            status_label = "Outside Group"
            custom_title = ""
            member_tag = ""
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
                member_tag = getattr(cm, "tag", "") or ""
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
            elif member_tag:
                role_badges.append(f"🏷 {html.escape(member_tag)}")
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
                text, kb = await self._build_studio_home(message.chat.id)
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            sub = plain_parts[1].lower().lstrip("/")

            if sub in ("list", "menu", "studio"):
                text, kb = await self._build_studio_home(message.chat.id)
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

            if sub in ("welcome", "goodbye", "greet", "greetings", "service"):
                text, kb = await self._build_greetings_home(message.chat.id)
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            if sub in ("lock", "locks"):
                text, kb = await self._build_locks_home(message.chat.id)
                await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
                return

            if sub in ("report", "reports", "mod"):
                text, kb = await self._build_mod_home(message.chat.id)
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
                    "Send <code>/change</code> to open the Sentinel Control Studio.",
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
                await callback.answer("Admins only.", show_alert=True)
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
                text, kb = await self._build_studio_home(chat_id)
                await self._safe_edit_panel(bot, chat_id, callback.message.message_id, text, kb)
                await callback.answer()
                return

            if action == "cmds":
                self._pending_input.pop((chat_id, uid), None)
                text, kb = await self._build_change_cmds_grid(chat_id)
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
                        f"<blockquote>Send your message now (bold, italics, and <b>Premium emojis</b> preserved).\n"
                        f"<b>Variables:</b> <code>{{user}}</code> <code>{{admin}}</code> <code>{{reason}}</code> "
                        f"<code>{{duration}}</code> <code>{{warns}}</code> <code>{{limit}}</code></blockquote>"
                    )
                else:
                    prompt = (
                        f"🎭 <b>{_sc(f'SEND STICKER FOR /{cmd.upper()}')}</b>\n"
                        f"<blockquote>Send any <b>sticker</b> (static, animated, video, or Premium) now.</blockquote>"
                    )
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✖️ Cancel", callback_data=f"schange:cancel:{cmd}")]])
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
            await message.reply(f"✅ <b>{html.escape(name)}</b> is now owner-approved to use Sentinel moderation &amp; studio tools.", parse_mode="HTML")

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

        # ===== MODERATION: BAN / DBAN / SBAN / TBAN, UNBAN, KICK / DKICK / KICKME =====
        @r.message(Command("ban", "dban", "sban"), grp)
        async def cmd_ban(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            cmd_tok = (message.text or "").split()[0].lower().lstrip("/").split("@")[0]
            delete_target = cmd_tok == "dban"
            silent = cmd_tok == "sban"

            if delete_target and not message.reply_to_message:
                await message.reply("Reply to a message with <code>/dban [reason]</code> to delete it and ban the sender.", parse_mode="HTML")
                return

            uid, name, reason = await self._extract_target(message)
            if not uid:
                await message.reply(f"Reply to a user or pass their ID/@username: <code>/{cmd_tok} [reason]</code>", parse_mode="HTML")
                return
            if await self.is_tg_admin(bot, message.chat.id, uid):
                if not silent:
                    await message.reply("Cannot ban a group admin.")
                return
            try:
                await bot.ban_chat_member(message.chat.id, uid)
                if delete_target and message.reply_to_message:
                    try:
                        await bot.delete_message(message.chat.id, message.reply_to_message.message_id)
                    except Exception:
                        pass
                if silent:
                    try:
                        await message.delete()
                    except Exception:
                        pass
                    return
                await self._send_action_reply(
                    bot, message, "ban", target_id=uid, target_name=name, reason=reason, reply_to_msg=not delete_target
                )
            except Exception as e:
                if not silent:
                    await message.reply(f"Failed to ban: {e}")

        @r.message(Command("tban"), grp)
        async def cmd_tban(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, rest = await self._extract_target(message)
            if not uid or not rest:
                await message.reply("Usage: reply or pass ID: <code>/tban 2d [reason]</code> (supports m, h, d, w)", parse_mode="HTML")
                return
            if await self.is_tg_admin(bot, message.chat.id, uid):
                await message.reply("Cannot ban a group admin.")
                return

            first, *tail = rest.split(maxsplit=1)
            dur = _parse_duration(first)
            if not dur or dur < timedelta(seconds=30) or dur > timedelta(days=365):
                await message.reply("Specify a valid duration between <code>30s</code> and <code>365d</code>, e.g. <code>/tban 2d Spam</code>.", parse_mode="HTML")
                return
            reason = tail[0].strip() if tail else ""
            until = datetime.now(timezone.utc) + dur
            try:
                await bot.ban_chat_member(message.chat.id, uid, until_date=until)
                await self._send_action_reply(
                    bot, message, "ban", target_id=uid, target_name=name, reason=reason, duration=f"for {first}"
                )
            except Exception as e:
                await message.reply(f"Failed to temp-ban: {e}")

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

        @r.message(Command("kick", "dkick"), grp)
        async def cmd_kick(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            cmd_tok = (message.text or "").split()[0].lower().lstrip("/").split("@")[0]
            delete_target = cmd_tok == "dkick"

            if delete_target and not message.reply_to_message:
                await message.reply("Reply to a message with <code>/dkick [reason]</code> to delete it and kick the sender.", parse_mode="HTML")
                return

            uid, name, reason = await self._extract_target(message)
            if not uid:
                await message.reply(f"Reply to a user or pass their ID/@username: <code>/{cmd_tok} [reason]</code>", parse_mode="HTML")
                return
            if await self.is_tg_admin(bot, message.chat.id, uid):
                await message.reply("Cannot kick a group admin.")
                return
            try:
                await bot.ban_chat_member(message.chat.id, uid)
                await bot.unban_chat_member(message.chat.id, uid)
                if delete_target and message.reply_to_message:
                    try:
                        await bot.delete_message(message.chat.id, message.reply_to_message.message_id)
                    except Exception:
                        pass
                await self._send_action_reply(
                    bot, message, "kick", target_id=uid, target_name=name, reason=reason, reply_to_msg=not delete_target
                )
            except Exception as e:
                await message.reply(f"Failed to kick: {e}")

        @r.message(Command("kickme"), grp)
        async def cmd_kickme(message: Message, bot: Bot):
            if not message.from_user:
                return
            uid = message.from_user.id
            if await self.is_tg_admin(bot, message.chat.id, uid):
                await message.reply("Nice try — I can't kick an admin.")
                return
            try:
                await bot.ban_chat_member(message.chat.id, uid)
                await bot.unban_chat_member(message.chat.id, uid)
                await message.reply(f"👋 {_mention(uid, message.from_user.full_name)} kicked themselves out.", parse_mode="HTML")
            except Exception as e:
                await message.reply(f"Couldn't kick you: {e}")

        # ===== MUTE / DMUTE / SMUTE, UNMUTE, WARN / DWARN, RESETWARNS =====
        @r.message(Command("mute", "dmute", "smute"), grp)
        async def cmd_mute(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            cmd_tok = (message.text or "").split()[0].lower().lstrip("/").split("@")[0]
            delete_target = cmd_tok == "dmute"
            silent = cmd_tok == "smute"

            if delete_target and not message.reply_to_message:
                await message.reply("Reply to a message with <code>/dmute [10m|2h|1d] [reason]</code>.", parse_mode="HTML")
                return

            uid, name, rest = await self._extract_target(message)
            if not uid:
                await message.reply(f"Reply to a user: <code>/{cmd_tok} [10m|2h|1d] [reason]</code>", parse_mode="HTML")
                return
            if await self.is_tg_admin(bot, message.chat.id, uid):
                if not silent:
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
                if delete_target and message.reply_to_message:
                    try:
                        await bot.delete_message(message.chat.id, message.reply_to_message.message_id)
                    except Exception:
                        pass
                if silent:
                    try:
                        await message.delete()
                    except Exception:
                        pass
                    return
                dur_txt = f"for {dur_token}" if dur else "permanently"
                await self._send_action_reply(
                    bot, message, "mute",
                    target_id=uid, target_name=name, reason=reason, duration=dur_txt, reply_to_msg=not delete_target,
                )
            except Exception as e:
                if not silent:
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

        @r.message(Command("warn", "dwarn"), grp)
        async def cmd_warn(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            cmd_tok = (message.text or "").split()[0].lower().lstrip("/").split("@")[0]
            delete_target = cmd_tok == "dwarn"

            if delete_target and not message.reply_to_message:
                await message.reply("Reply to a message with <code>/dwarn [reason]</code> to delete it and warn the sender.", parse_mode="HTML")
                return

            uid, name, reason = await self._extract_target(message)
            if not uid or await self.is_tg_admin(bot, message.chat.id, uid):
                return

            if delete_target and message.reply_to_message:
                try:
                    await bot.delete_message(message.chat.id, message.reply_to_message.message_id)
                except Exception:
                    pass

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
                        duration="for 1h", warns=cnt, limit=limit, reply_to_msg=not delete_target,
                    )
                except Exception as e:
                    await message.reply(f"Warned ({cnt}/{limit}), mute failed: {e}")
            else:
                await self._send_action_reply(
                    bot, message, "warn",
                    target_id=uid, target_name=name, reason=reason, warns=cnt, limit=limit, reply_to_msg=not delete_target,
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
            await message.reply("💬 <b>Active Group Triggers &amp; Reactions:</b>\n" + "\n".join(lines), parse_mode="HTML")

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
