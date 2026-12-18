import io
import os
import time
from typing import Optional
from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.filters import Command
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Message,
)
from sentinel_cards import render_leaderboard_card, render_rank_card
from sentinel_db import SentinelDB
from sentinel_gemini import SentinelAI, detect_language_offline


def _parse_id_set(env_name: str) -> set[int]:
    raw = os.getenv(env_name, "")
    return {int(x.strip()) for x in raw.split(",") if x.strip().lstrip("-").isdigit()}


class SentinelFeatureHandlers:
    def __init__(self, db: SentinelDB, ai: SentinelAI):
        self.db = db
        self.ai = ai
        self.router = Router(name="sentinel_features")
        self.authorized_ids = _parse_id_set("OWNER_ID") | _parse_id_set("AUTHORIZED_IDS")
        self._avatar_cache: dict[int, tuple[float, Optional[bytes]]] = {}
        self._card_cache: dict[tuple[int, str], tuple[float, bytes]] = {}
        self._register()

    # ---------- EXEMPTION CHECK (Feature #1) ----------
    async def is_admin_or_authorized(self, bot: Bot, chat_id: int, user_id: int) -> bool:
        if user_id in self.authorized_ids:
            return True
        try:
            member = await bot.get_chat_member(chat_id, user_id)
            return member.status in (ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR)
        except Exception:
            return False

    async def is_exempt_from_moderation(self, bot: Bot, chat_id: int, user_id: int) -> bool:
        """True for Sentinel-authorized users, group admins/mods with rights, and /approve members."""
        if await self.is_admin_or_authorized(bot, chat_id, user_id):
            return True
        return await self.db.is_approved(chat_id, user_id)

    # ---------- AVATAR & CARD HELPERS ----------
    async def _fetch_avatar(self, bot: Bot, user_id: int) -> Optional[bytes]:
        now = time.time()
        cached = self._avatar_cache.get(user_id)
        if cached and now - cached[0] < 600:
            return cached[1]
        data = None
        try:
            photos = await bot.get_user_profile_photos(user_id, limit=1)
            if photos.total_count > 0:
                file_id = photos.photos[0][0].file_id
                buf = io.BytesIO()
                await bot.download(file_id, destination=buf)
                data = buf.getvalue()
        except Exception:
            data = None
        self._avatar_cache[user_id] = (now, data)
        return data

    def _board_keyboard(self, active: str) -> InlineKeyboardMarkup:
        tabs = [("daily", "Daily"), ("weekly", "Weekly"), ("monthly", "Monthly"), ("all", "All-Time"), ("rep", "Rep")]
        buttons = [
            InlineKeyboardButton(
                text=f"• {label} •" if key == active else label,
                callback_data=f"slb:{key}",
            )
            for key, label in tabs
        ]
        return InlineKeyboardMarkup(inline_keyboard=[buttons[:3], buttons[3:]])

    async def _build_board_image(self, bot: Bot, chat_id: int, chat_title: str, period: str) -> bytes:
        now = time.time()
        key = (chat_id, period)
        cached = self._card_cache.get(key)
        if cached and now - cached[0] < 25:
            return cached[1]
        rows = await self.db.get_leaderboard(chat_id, period=period, limit=10)
        avatars = {}
        for r in rows:
            avatars[r["user_id"]] = await self._fetch_avatar(bot, r["user_id"])
        png = render_leaderboard_card(period, chat_title, rows, avatars)
        self._card_cache[key] = (now, png)
        return png

    def _classify_msg_type(self, message: Message) -> str:
        if message.sticker:
            return "sticker"
        if message.animation:
            return "gif"
        if message.photo:
            return "photo"
        if message.video or message.video_note:
            return "video"
        if message.voice or message.audio:
            return "audio"
        return "text"

    # ---------- REGISTER ROUTES ----------
    def _register(self) -> None:
        r = self.router

        # /approve & /unapprove
        @r.message(Command("approve"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
        async def cmd_approve(message: Message, bot: Bot):
            if not message.from_user or not await self.is_admin_or_authorized(bot, message.chat.id, message.from_user.id):
                return
            if not message.reply_to_message or not message.reply_to_message.from_user:
                await message.reply("Reply to a member's message with /approve.")
                return
            target = message.reply_to_message.from_user
            await self.db.approve_user(message.chat.id, target.id, target.full_name, message.from_user.id)
            await message.reply(f"✅ <b>{target.full_name}</b> is now approved and exempted from Sentinel moderation.", parse_mode="HTML")

        @r.message(Command("unapprove"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
        async def cmd_unapprove(message: Message, bot: Bot):
            if not message.from_user or not await self.is_admin_or_authorized(bot, message.chat.id, message.from_user.id):
                return
            if not message.reply_to_message or not message.reply_to_message.from_user:
                await message.reply("Reply to a member's message with /unapprove.")
                return
            target = message.reply_to_message.from_user
            await self.db.unapprove_user(message.chat.id, target.id)
            await message.reply(f"🚫 Removed <b>{target.full_name}</b> from Sentinel's approved list.", parse_mode="HTML")

        # /ignore & /unignore (for userbots / music assistants)
        @r.message(Command("ignore"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
        async def cmd_ignore(message: Message, bot: Bot):
            if not message.from_user or not await self.is_admin_or_authorized(bot, message.chat.id, message.from_user.id):
                return
            if not message.reply_to_message or not message.reply_to_message.from_user:
                await message.reply("Reply to a userbot's message with /ignore to exclude it from leaderboards.")
                return
            target = message.reply_to_message.from_user
            await self.db.ignore_user(message.chat.id, target.id, target.full_name, message.from_user.id)
            await message.reply(f"🤖 <b>{target.full_name}</b> is now excluded from all stats and leaderboards.", parse_mode="HTML")

        @r.message(Command("unignore"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
        async def cmd_unignore(message: Message, bot: Bot):
            if not message.from_user or not await self.is_admin_or_authorized(bot, message.chat.id, message.from_user.id):
                return
            if not message.reply_to_message or not message.reply_to_message.from_user:
                return
            target = message.reply_to_message.from_user
            await self.db.unignore_user(message.chat.id, target.id)
            await message.reply(f"✅ <b>{target.full_name}</b> will be counted in stats again.", parse_mode="HTML")

        # /setstats <messages> [rep]
        @r.message(Command("setstats"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
        async def cmd_setstats(message: Message, bot: Bot):
            if not message.from_user or not await self.is_admin_or_authorized(bot, message.chat.id, message.from_user.id):
                return
            if not message.reply_to_message or not message.reply_to_message.from_user:
                await message.reply("Reply to a member's message: <code>/setstats 5380 123</code>", parse_mode="HTML")
                return
            parts = (message.text or "").split()[1:]
            if not parts or not parts[0].isdigit():
                await message.reply("Usage: <code>/setstats &lt;messages&gt; [rep]</code>", parse_mode="HTML")
                return
            msgs = int(parts[0])
            rep = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
            target = message.reply_to_message.from_user
            await self.db.set_legacy_stats(message.chat.id, target.id, target.full_name, target.username or "", msgs, rep)
            self._card_cache.clear()
            await message.reply(f"✅ Updated legacy stats for <b>{target.full_name}</b> (Messages: {msgs:,}" + (f", Rep: {rep:,})" if rep is not None else ")"), parse_mode="HTML")

        # /rep
        @r.message(Command("rep"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
        async def cmd_rep(message: Message):
            if not message.from_user or message.from_user.is_bot:
                return
            if not message.reply_to_message or not message.reply_to_message.from_user:
                await message.reply("Reply to a member's message with /rep to give them +1 reputation.")
                return
            target = message.reply_to_message.from_user
            if target.is_bot:
                await message.reply("Bots cannot receive reputation.")
                return
            if target.id == message.from_user.id:
                await message.reply("You cannot give reputation to yourself.")
                return
            ok, new_rep, wait_mins = await self.db.give_rep(
                message.chat.id, message.from_user.id, target.id, target.full_name, target.username or ""
            )
            if not ok:
                await message.reply(f"⏳ Rep cooldown active. Try again in {wait_mins} min.")
                return
            self._card_cache.pop((message.chat.id, "rep"), None)
            await message.reply(f"⚡ <b>+1 Rep</b> to <b>{target.full_name}</b>! Total Rep: <b>{new_rep:,}</b>", parse_mode="HTML")

        # Leaderboard commands: /lb, /daily, /weekly, /monthly, /replist, and "rep list"
        async def _send_board(message: Message, bot: Bot, period: str):
            png = await self._build_board_image(bot, message.chat.id, message.chat.title or "Group", period)
            await message.reply_photo(
                photo=BufferedInputFile(png, filename=f"sentinel_{period}.png"),
                reply_markup=self._board_keyboard(period),
            )

        @r.message(Command("lb"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
        async def cmd_lb(message: Message, bot: Bot):
            await _send_board(message, bot, "all")

        @r.message(Command("daily"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
        async def cmd_daily(message: Message, bot: Bot):
            await _send_board(message, bot, "daily")

        @r.message(Command("weekly"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
        async def cmd_weekly(message: Message, bot: Bot):
            await _send_board(message, bot, "weekly")

        @r.message(Command("monthly"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
        async def cmd_monthly(message: Message, bot: Bot):
            await _send_board(message, bot, "monthly")

        @r.message(Command("replist"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
        async def cmd_replist(message: Message, bot: Bot):
            await _send_board(message, bot, "rep")

        @r.message(F.text.lower().in_({"rep list", "replist"}), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
        async def txt_replist(message: Message, bot: Bot):
            await _send_board(message, bot, "rep")

        # Inline switcher callback
        @r.callback_query(F.data.startswith("slb:"))
        async def cb_switch_board(callback: CallbackQuery, bot: Bot):
            if not callback.message:
                return
            period = callback.data.split(":", 1)[1]
            png = await self._build_board_image(bot, callback.message.chat.id, callback.message.chat.title or "Group", period)
            try:
                await callback.message.edit_media(
                    media=InputMediaPhoto(media=BufferedInputFile(png, filename=f"sentinel_{period}.png")),
                    reply_markup=self._board_keyboard(period),
                )
            except Exception:
                pass
            await callback.answer()

        # /rank
        @r.message(Command("rank"), F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
        async def cmd_rank(message: Message, bot: Bot):
            target = (
                message.reply_to_message.from_user
                if message.reply_to_message and message.reply_to_message.from_user
                else message.from_user
            )
            if not target or target.is_bot:
                return
            rank_data = await self.db.get_user_rank(message.chat.id, target.id)
            if not rank_data:
                await message.reply("No stats recorded for this member yet.")
                return
            av = await self._fetch_avatar(bot, target.id)
            png = render_rank_card(rank_data, message.chat.title or "Group", av)
            await message.reply_photo(photo=BufferedInputFile(png, filename="sentinel_rank.png"))

    # ---------- CALL THIS FROM YOUR LIVE GROUP MESSAGE HANDLER ----------
    async def process_group_message(self, message: Message, bot: Bot) -> dict:
        """
        1) Skips bots, channels, and /ignore accounts.
        2) Counts member text, photos, stickers, GIFs, videos, and audio.
        3) Returns {"exempt": bool, "analysis": dict} so your main bot skips warnings/mutes when exempt=True.
        """
        if message.sender_chat or not message.from_user or message.from_user.is_bot:
            return {"counted": False, "exempt": True, "analysis": None}

        chat_id = message.chat.id
        user = message.from_user
        if await self.db.is_ignored(chat_id, user.id):
            return {"counted": False, "exempt": True, "analysis": None}

        msg_type = self._classify_msg_type(message)
        text = (message.text or message.caption or "").strip()
        exempt = await self.is_exempt_from_moderation(bot, chat_id, user.id)

        if exempt or not text:
            analysis = {
                "is_hate_speech": False,
                "is_toxic": False,
                "severity": "none",
                "language": detect_language_offline(text) if text else msg_type.capitalize(),
                "reason": "",
            }
        else:
            analysis = await self.ai.analyze_message(text)

        is_hate = bool(analysis["is_hate_speech"])
        is_warn = (not exempt) and (is_hate or analysis["severity"] in ("medium", "high"))

        await self.db.record_live_message(
            chat_id=chat_id,
            user_id=user.id,
            display_name=user.full_name,
            username=user.username or "",
            tg_message_id=message.message_id,
            msg_type=msg_type,
            language=analysis["language"],
            is_hate_speech=is_hate,
            is_warned=is_warn,
        )
        return {"counted": True, "exempt": exempt, "analysis": analysis, "should_warn": is_warn}
