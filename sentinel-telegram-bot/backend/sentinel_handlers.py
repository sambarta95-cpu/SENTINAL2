from sentinel_tags import compute_framed_sleek_badge, sync_auto_tag
import html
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
from sentinel_cards import CARD_TEMPLATES, render_leaderboard_card, render_rank_card
from sentinel_db import SentinelDB
from sentinel_gemini import SentinelAI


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

    async def is_admin_or_authorized(self, bot: Bot, chat_id: int, user_id: int) -> bool:
        if user_id in self.authorized_ids:
            return True
        try:
            member = await bot.get_chat_member(chat_id, user_id)
            return member.status in (ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR)
        except Exception:
            return False

    async def is_exempt_from_moderation(self, bot: Bot, chat_id: int, user_id: int) -> bool:
        if await self.is_admin_or_authorized(bot, chat_id, user_id):
            return True
        return await self.db.is_approved(chat_id, user_id)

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

    def _rank_button_keyboard(self, owner_uid: int) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🎨 Customize Card", callback_data=f"scard:{owner_uid}:open:menu")]
            ]
        )

    def _card_customizer_keyboard(self, owner_uid: int, prefs: dict[str, str]) -> InlineKeyboardMarkup:
        cur_tpl = prefs.get("template", "sentinel_signature")
        if cur_tpl == "midnight_violet":
            cur_tpl = "sentinel_signature"
        cur_shape = prefs.get("avatar_shape", "circle")
        tpl_items = list(CARD_TEMPLATES.items())
        rows = []
        for i in range(0, len(tpl_items), 3):
            rows.append([
                InlineKeyboardButton(
                    text=("✓ " if k == cur_tpl else "") + v["label"],
                    callback_data=f"scard:{owner_uid}:tpl:{k}",
                )
                for k, v in tpl_items[i : i + 3]
            ])
        rows.append([
            InlineKeyboardButton(
                text=("✓ " if cur_shape == "circle" else "") + "Circle Avatar",
                callback_data=f"scard:{owner_uid}:shape:circle",
            ),
            InlineKeyboardButton(
                text=("✓ " if cur_shape == "rounded" else "") + "Rounded Avatar",
                callback_data=f"scard:{owner_uid}:shape:rounded",
            ),
        ])
        rows.append([InlineKeyboardButton(text="✅ Done", callback_data=f"scard:{owner_uid}:close:menu")])
        return InlineKeyboardMarkup(inline_keyboard=rows)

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

    def _register(self) -> None:
        r = self.router
        grp = F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP})

        # ... your existing @r.message(Command("rank"), grp), /lb, /rep handlers ...

        @r.message(Command("quote", "q"), grp)
        async def cmd_quote(message: Message):
            if not message.from_user or not message.reply_to_message:
                await message.reply(
                    "Reply to a message with <code>/quote</code> to save it to the Quote Vault.",
                    parse_mode="HTML",
                )
                return
            rep = message.reply_to_message
            txt = (rep.text or rep.caption or "").strip()
            if not txt or not rep.from_user:
                await message.reply("Reply to a text message to quote it.")
                return
            await self.db.add_quote(
                message.chat.id,
                rep.from_user.id,
                rep.from_user.full_name,
                txt,
                message.from_user.id,
            )
            await message.reply(
                "📜 <b>Saved to the Group Quote Vault!</b> View it in the Sentinel Mini App.",
                parse_mode="HTML",
            )

        # /approve & /unapprove
        @r.message(Command("approve"), grp)
        async def cmd_approve(message: Message, bot: Bot):
            if not message.from_user or not await self.is_admin_or_authorized(bot, message.chat.id, message.from_user.id):
                return
            if not message.reply_to_message or not message.reply_to_message.from_user:
                await message.reply("Reply to a member's message with /approve.")
                return
            target = message.reply_to_message.from_user
            await self.db.approve_user(message.chat.id, target.id, target.full_name, message.from_user.id)
            await message.reply(f"✅ <b>{target.full_name}</b> is now approved and exempted from moderation.", parse_mode="HTML")

        @r.message(Command("unapprove"), grp)
        async def cmd_unapprove(message: Message, bot: Bot):
            if not message.from_user or not await self.is_admin_or_authorized(bot, message.chat.id, message.from_user.id):
                return
            if not message.reply_to_message or not message.reply_to_message.from_user:
                await message.reply("Reply to a member's message with /unapprove.")
                return
            target = message.reply_to_message.from_user
            await self.db.unapprove_user(message.chat.id, target.id)
            await message.reply(f"🚫 Removed <b>{target.full_name}</b> from the approved list.", parse_mode="HTML")

        # /ignore & /unignore
        @r.message(Command("ignore"), grp)
        async def cmd_ignore(message: Message, bot: Bot):
            if not message.from_user or not await self.is_admin_or_authorized(bot, message.chat.id, message.from_user.id):
                return
            if not message.reply_to_message or not message.reply_to_message.from_user:
                await message.reply("Reply to a userbot's message with /ignore to exclude it from leaderboards.")
                return
            target = message.reply_to_message.from_user
            await self.db.ignore_user(message.chat.id, target.id, target.full_name, message.from_user.id)
            await message.reply(f"🤖 <b>{target.full_name}</b> is now excluded from all stats and leaderboards.", parse_mode="HTML")

        @r.message(Command("unignore"), grp)
        async def cmd_unignore(message: Message, bot: Bot):
            if not message.from_user or not await self.is_admin_or_authorized(bot, message.chat.id, message.from_user.id):
                return
            if not message.reply_to_message or not message.reply_to_message.from_user:
                return
            target = message.reply_to_message.from_user
            await self.db.unignore_user(message.chat.id, target.id)
            await message.reply(f"✅ <b>{target.full_name}</b> will be counted in stats again.", parse_mode="HTML")

        # /setstats <messages> [rep]
        @r.message(Command("setstats"), grp)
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
            await message.reply(
                f"✅ Updated stats for <b>{target.full_name}</b> (Messages: {msgs:,}"
                + (f", Rep: {rep:,})" if rep is not None else ")"),
                parse_mode="HTML",
            )

        # /rep
        @r.message(Command("rep"), grp)
        async def cmd_rep(message: Message):
            if not message.from_user or message.from_user.is_bot:
                return
            if not message.reply_to_message or not message.reply_to_message.from_user:
                await message.reply("Reply to a member's message with /rep to give them +1 reputation.")
                return
            target = message.reply_to_message.from_user
            if target.is_bot or target.id == message.from_user.id:
                return
            ok, new_rep, wait_mins = await self.db.give_rep(
                message.chat.id, message.from_user.id, target.id, target.full_name, target.username or ""
            )
            if not ok:
                await message.reply(f"⏳ Rep cooldown active. Try again in {wait_mins} min.")
                return
            self._card_cache.pop((message.chat.id, "rep"), None)
            await message.reply(f"⚡ <b>+1 Rep</b> to <b>{target.full_name}</b>! Total Rep: <b>{new_rep:,}</b>", parse_mode="HTML")

        # Leaderboards
        async def _send_board(message: Message, bot: Bot, period: str):
            png = await self._build_board_image(bot, message.chat.id, message.chat.title or "Group", period)
            await message.reply_photo(
                photo=BufferedInputFile(png, filename=f"sentinel_{period}.png"),
                reply_markup=self._board_keyboard(period),
            )

        @r.message(Command("lb"), grp)
        async def cmd_lb(message: Message, bot: Bot):
            await _send_board(message, bot, "all")

        @r.message(Command("daily"), grp)
        async def cmd_daily(message: Message, bot: Bot):
            await _send_board(message, bot, "daily")

        @r.message(Command("weekly"), grp)
        async def cmd_weekly(message: Message, bot: Bot):
            await _send_board(message, bot, "weekly")

        @r.message(Command("monthly"), grp)
        async def cmd_monthly(message: Message, bot: Bot):
            await _send_board(message, bot, "monthly")

        @r.message(Command("replist"), grp)
        async def cmd_replist(message: Message, bot: Bot):
            await _send_board(message, bot, "rep")

        @r.message(F.text.lower().in_({"rep list", "replist"}), grp)
        async def txt_replist(message: Message, bot: Bot):
            await _send_board(message, bot, "rep")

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

        # /rank (includes inline Customize Card button below)
        @r.message(Command("rank"), grp)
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
            prefs = await self.db.get_card_prefs(target.id)
            av = await self._fetch_avatar(bot, target.id)
            png = render_rank_card(rank_data, message.chat.title or "Group", av, prefs=prefs)
            await message.reply_photo(
                photo=BufferedInputFile(png, filename="sentinel_rank.png"),
                reply_markup=self._rank_button_keyboard(target.id),
            )

        # /card — interactive rank card customizer
        @r.message(Command("card"), grp)
        async def cmd_card(message: Message, bot: Bot):
            if not message.from_user or message.from_user.is_bot:
                return
            uid = message.from_user.id
            rank_data = await self.db.get_user_rank(message.chat.id, uid)
            if not rank_data:
                await message.reply("Send a message in the group first so Sentinel can generate your card!")
                return
            prefs = await self.db.get_card_prefs(uid)
            av = await self._fetch_avatar(bot, uid)
            png = render_rank_card(rank_data, message.chat.title or "Group", av, prefs=prefs)
            await message.reply_photo(
                photo=BufferedInputFile(png, filename="sentinel_card_preview.png"),
                caption="🎨 <b>Customize Your Rank Card</b>\nTap a theme or avatar shape below.\nTip: Set a custom tagline with <code>/setbio Your Tagline</code> (or <code>/setbio clear</code>).",
                parse_mode="HTML",
                reply_markup=self._card_customizer_keyboard(uid, prefs),
            )

        @r.callback_query(F.data.startswith("scard:"))
        async def cb_customize_card(callback: CallbackQuery, bot: Bot):
            if not callback.message or not callback.from_user:
                return
            parts = callback.data.split(":")
            if len(parts) != 4:
                await callback.answer()
                return
            owner_uid, kind, val = int(parts[1]), parts[2], parts[3]
            if callback.from_user.id != owner_uid:
                await callback.answer("Run /rank or /card to customize your own card!", show_alert=True)
                return

            # Open customizer inline under /rank
            if kind == "open":
                prefs = await self.db.get_card_prefs(owner_uid)
                try:
                    await callback.message.edit_caption(
                        caption="🎨 <b>Customize Your Rank Card</b>\nTap a theme or avatar shape below.\nTip: Set a custom tagline with <code>/setbio Your Tagline</code>.",
                        parse_mode="HTML",
                        reply_markup=self._card_customizer_keyboard(owner_uid, prefs),
                    )
                except Exception:
                    try:
                        await callback.message.edit_reply_markup(
                            reply_markup=self._card_customizer_keyboard(owner_uid, prefs)
                        )
                    except Exception:
                        pass
                await callback.answer()
                return

            # Collapse customizer back to single Customize Card button
            if kind == "close":
                try:
                    await callback.message.edit_caption(
                        caption="",
                        reply_markup=self._rank_button_keyboard(owner_uid),
                    )
                except Exception:
                    try:
                        await callback.message.edit_reply_markup(
                            reply_markup=self._rank_button_keyboard(owner_uid)
                        )
                    except Exception:
                        pass
                await callback.answer("Saved!")
                return

            if kind == "tpl" and val in CARD_TEMPLATES:
                prefs = await self.db.set_card_prefs(owner_uid, template=val)
            elif kind == "shape" and val in {"rounded", "circle"}:
                prefs = await self.db.set_card_prefs(owner_uid, avatar_shape=val)
            else:
                await callback.answer()
                return

            rank_data = await self.db.get_user_rank(callback.message.chat.id, owner_uid)
            if rank_data:
                av = await self._fetch_avatar(bot, owner_uid)
                png = render_rank_card(rank_data, callback.message.chat.title or "Group", av, prefs=prefs)
                try:
                    await callback.message.edit_media(
                        media=InputMediaPhoto(
                            media=BufferedInputFile(png, filename="sentinel_card_preview.png"),
                            caption="🎨 <b>Card Updated!</b> Tap another option, <b>Done</b>, or run <code>/setbio Your Tagline</code>.",
                            parse_mode="HTML",
                        ),
                        reply_markup=self._card_customizer_keyboard(owner_uid, prefs),
                    )
                except Exception:
                    pass
            await callback.answer("Card style saved!")

        # /setbio <tagline | clear>
        @r.message(Command("setbio"), grp)
        async def cmd_setbio(message: Message):
            if not message.from_user or message.from_user.is_bot:
                return
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) < 2 or not parts[1].strip():
                await message.reply("Usage: <code>/setbio Your custom tagline</code> (or <code>/setbio clear</code>)", parse_mode="HTML")
                return
            bio = "" if parts[1].strip().lower() == "clear" else parts[1].strip()[:38]
            await self.db.set_card_prefs(message.from_user.id, tagline=bio)
            await message.reply("✅ Card tagline cleared." if not bio else f"✅ Card tagline saved: <b>{bio}</b>\nRun <code>/rank</code> to view it.", parse_mode="HTML")
