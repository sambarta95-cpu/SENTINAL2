import asyncio
import html
import os
import re
import time
from typing import Any, Awaitable, Callable
from aiogram import BaseMiddleware, Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, TelegramObject
from sentinel_db import SentinelDB


def _parse_id_set(env_name: str) -> set[int]:
    raw = os.getenv(env_name, "")
    return {int(x.strip()) for x in raw.split(",") if x.strip().lstrip("-").isdigit()}


_SMALL_CAPS = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢ",
)


def _sc(text: str) -> str:
    return text.translate(_SMALL_CAPS)


MEMBER_DISABLEABLE: list[tuple[str, str]] = [
    ("rank", "Rank Card"),
    ("card", "Card Studio"),
    ("setbio", "Card Bio"),
    ("lb", "All-Time LB"),
    ("daily", "Daily LB"),
    ("weekly", "Weekly LB"),
    ("monthly", "Monthly LB"),
    ("rep", "Give Rep"),
    ("replist", "Rep Board"),
    ("info", "User Info"),
    ("quote", "Save Quote"),
    ("adminlist", "Admin List"),
    ("filters", "Filters List"),
    ("report", "Reports/@admin"),
    ("kickme", "KickMe"),
]

ADMIN_DISABLEABLE: list[tuple[str, str]] = [
    ("ban", "Ban / dban / tban"),
    ("unban", "Unban"),
    ("kick", "Kick / dkick"),
    ("mute", "Mute / dmute"),
    ("unmute", "Unmute"),
    ("warn", "Warn / dwarn"),
    ("resetwarns", "Reset Warns"),
    ("fban", "Fed-Ban"),
    ("unfban", "Un-Fed-Ban"),
    ("del", "Delete Msg"),
    ("purge", "Purge / spurge"),
    ("pin", "Pin / Unpin"),
    ("promote", "Promote"),
    ("demote", "Demote"),
    ("settag", "Set Tag"),
    ("lock", "Locks"),
    ("blacklist", "Blacklist"),
    ("react", "Word Reacts"),
    ("filter", "Word Filters"),
    ("welcome", "Welcome"),
    ("goodbye", "Goodbye"),
    ("approve", "Approve"),
    ("ignore", "Ignore"),
    ("setstats", "Set Stats"),
]

MEMBER_CMD_SET = {k for k, _ in MEMBER_DISABLEABLE}
ADMIN_CMD_SET = {k for k, _ in ADMIN_DISABLEABLE}
ALL_DISABLEABLE_MAP = dict(MEMBER_DISABLEABLE + ADMIN_DISABLEABLE)
ALL_DISABLEABLE_SET = set(ALL_DISABLEABLE_MAP.keys())

CMD_ALIASES: dict[str, str] = {
    "dban": "ban", "sban": "ban", "tban": "ban",
    "dkick": "kick",
    "dmute": "mute", "smute": "mute",
    "dwarn": "warn",
    "spurge": "purge",
    "unpin": "pin", "unpinall": "pin",
    "admins": "adminlist", "staff": "adminlist",
    "unlock": "lock", "locks": "lock",
    "addblock": "blacklist", "rmblock": "blacklist", "blacklistmode": "blacklist",
    "reacts": "react", "unreact": "react", "rmreact": "react",
    "stop": "filter",
    "setwelcome": "welcome", "cleanwelcome": "welcome",
    "setgoodbye": "goodbye",
    "unapprove": "approve",
    "unignore": "ignore",
    "fbanlist": "fban",
    "reports": "report",
    "q": "quote",
}

NEVER_DISABLEABLE = {
    "disable", "enable", "disabled", "disableable",
    "change", "changes", "grantadmin", "revokeadmin", "approvedadmins", "aimod", "start", "help",
}

ADMIN_PING_RE = re.compile(r"(?<!\w)@admins?(?!\w)", re.IGNORECASE)


class SentinelDisableManager:
    def __init__(self, db: SentinelDB):
        self.db = db
        self.router = Router(name="sentinel_disable")
        self.owner_ids = _parse_id_set("OWNER_ID") | _parse_id_set("AUTHORIZED_IDS")
        self._cache: dict[int, tuple[float, set[str]]] = {}
        self._chat_seen: dict[int, float] = {}
        self._register()

    def invalidate(self, chat_id: int) -> None:
        self._cache.pop(chat_id, None)

    async def get_disabled(self, chat_id: int) -> set[str]:
        now = time.time()
        hit = self._cache.get(chat_id)
        if hit and now - hit[0] < 12:
            return hit[1]
        res = await self.db.get_disabled_cmds(chat_id)
        self._cache[chat_id] = (now, res)
        return res

    async def is_owner(self, bot: Bot, chat_id: int, user_id: int) -> bool:
        if user_id in self.owner_ids:
            return True
        try:
            m = await bot.get_chat_member(chat_id, user_id)
            return m.status == ChatMemberStatus.CREATOR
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
            m = await bot.get_chat_member(chat_id, user_id)
            return m.status in (ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR)
        except Exception:
            return False

    async def touch_chat(self, message: Message) -> None:
        if message.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
            return
        now = time.time()
        if now - self._chat_seen.get(message.chat.id, 0.0) > 600:
            self._chat_seen[message.chat.id] = now
            try:
                await self.db.upsert_chat(message.chat.id, message.chat.title or "Group", message.chat.username or "")
            except Exception:
                pass

    async def build_panel(self, chat_id: int, tab: str = "member", notice: str = "") -> tuple[str, InlineKeyboardMarkup]:
        disabled = await self.get_disabled(chat_id)
        items = MEMBER_DISABLEABLE if tab == "member" else ADMIN_DISABLEABLE

        rows: list[list[InlineKeyboardButton]] = [
            [
                InlineKeyboardButton(
                    text=("• Member Cmds •" if tab == "member" else "Member Cmds"),
                    callback_data="sdis:tab:member",
                ),
                InlineKeyboardButton(
                    text=("• Admin Processes •" if tab == "admin" else "Admin Processes"),
                    callback_data="sdis:tab:admin",
                ),
            ]
        ]

        buf: list[InlineKeyboardButton] = []
        for cmd, _ in items:
            icon = "🔴" if cmd in disabled else "🟢"
            buf.append(InlineKeyboardButton(text=f"{icon} /{cmd}", callback_data=f"sdis:t:{tab}:{cmd}"))
            if len(buf) == 3:
                rows.append(buf)
                buf = []
        if buf:
            rows.append(buf)

        rows.append([
            InlineKeyboardButton(text="🔴 Disable Member Cmds", callback_data=f"sdis:alloff:{tab}"),
            InlineKeyboardButton(text="🟢 Enable All", callback_data=f"sdis:allon:{tab}"),
        ])
        rows.append([
            InlineKeyboardButton(text="🏠 Studio", callback_data="schange:home"),
            InlineKeyboardButton(text="✖️ Close", callback_data="sdis:close"),
        ])

        top = f"✨ <i>{html.escape(notice)}</i>\n\n" if notice else ""
        off_list = ", ".join(f"<code>/{c}</code>" for c in sorted(disabled)) if disabled else "<i>None</i>"
        text = (
            f"{top}"
            f"🚦 <b>{_sc('COMMAND & PROCESS SWITCHES')}</b>\n"
            f"<blockquote>"
            f"Tap any item to toggle it <b>ON (🟢)</b> or <b>OFF (🔴)</b>.\n"
            f"• <b>Member Cmds:</b> Admins bypass when OFF.\n"
            f"• <b>Admin Processes:</b> Only Group Owner bypasses when OFF.\n\n"
            f"<b>{_sc('Disabled')} ({len(disabled)}):</b> {off_list}"
            f"</blockquote>"
        )
        return text, InlineKeyboardMarkup(inline_keyboard=rows)

    def middleware(self) -> "DisabledCommandMiddleware":
        return DisabledCommandMiddleware(self)

    def _normalize(self, raw: str) -> str:
        tok = raw.strip().lower().lstrip("/").split("@")[0]
        return CMD_ALIASES.get(tok, tok)

    def _register(self) -> None:
        r = self.router
        grp = F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP})

        @r.message(Command("disable"), grp)
        async def cmd_disable(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split()[1:]
            if not parts:
                text, kb = await self.build_panel(message.chat.id, "member")
                await message.reply(text, parse_mode="HTML", reply_markup=kb)
                return

            if parts[0].lower() == "all":
                await self.db.set_many_cmds_disabled(message.chat.id, list(MEMBER_CMD_SET), True, message.from_user.id)
                self.invalidate(message.chat.id)
                text, kb = await self.build_panel(message.chat.id, "member", notice="Disabled all member commands.")
                await message.reply(text, parse_mode="HTML", reply_markup=kb)
                return

            changed = [self._normalize(p) for p in parts if self._normalize(p) in ALL_DISABLEABLE_SET]
            if not changed:
                await message.reply("❌ No valid disableable commands matched. Run <code>/disableable</code>.", parse_mode="HTML")
                return
            if any(c in ADMIN_CMD_SET for c in changed) and not await self.is_owner(bot, message.chat.id, message.from_user.id):
                await message.reply("⚠️ Only the <b>group owner</b> can disable admin processes.", parse_mode="HTML")
                return

            await self.db.set_many_cmds_disabled(message.chat.id, changed, True, message.from_user.id)
            self.invalidate(message.chat.id)
            tab = "admin" if all(c in ADMIN_CMD_SET for c in changed) else "member"
            text, kb = await self.build_panel(message.chat.id, tab, notice=f"Disabled: {', '.join('/' + c for c in changed)}")
            await message.reply(text, parse_mode="HTML", reply_markup=kb)

        @r.message(Command("enable"), grp)
        async def cmd_enable(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split()[1:]
            if not parts:
                text, kb = await self.build_panel(message.chat.id, "member")
                await message.reply(text, parse_mode="HTML", reply_markup=kb)
                return

            if parts[0].lower() == "all":
                if await self.is_owner(bot, message.chat.id, message.from_user.id):
                    await self.db.clear_disabled_cmds(message.chat.id)
                else:
                    await self.db.set_many_cmds_disabled(message.chat.id, list(MEMBER_CMD_SET), False, message.from_user.id)
                self.invalidate(message.chat.id)
                text, kb = await self.build_panel(message.chat.id, "member", notice="Re-enabled commands.")
                await message.reply(text, parse_mode="HTML", reply_markup=kb)
                return

            changed = [self._normalize(p) for p in parts if self._normalize(p) in ALL_DISABLEABLE_SET]
            if not changed:
                await message.reply("❌ No valid command names matched. Use <code>/enable rank</code> or <code>/enable all</code>.", parse_mode="HTML")
                return
            if any(c in ADMIN_CMD_SET for c in changed) and not await self.is_owner(bot, message.chat.id, message.from_user.id):
                await message.reply("⚠️ Only the <b>group owner</b> can re-enable admin processes.", parse_mode="HTML")
                return

            await self.db.set_many_cmds_disabled(message.chat.id, changed, False, message.from_user.id)
            self.invalidate(message.chat.id)
            tab = "admin" if all(c in ADMIN_CMD_SET for c in changed) else "member"
            text, kb = await self.build_panel(message.chat.id, tab, notice=f"Enabled: {', '.join('/' + c for c in changed)}")
            await message.reply(text, parse_mode="HTML", reply_markup=kb)

        @r.message(Command("disabled"), grp)
        async def cmd_disabled_list(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            text, kb = await self.build_panel(message.chat.id, "member")
            await message.reply(text, parse_mode="HTML", reply_markup=kb)

        @r.message(Command("disableable"), grp)
        async def cmd_disableable(message: Message):
            m_list = ", ".join(f"<code>/{k}</code>" for k, _ in MEMBER_DISABLEABLE)
            a_list = ", ".join(f"<code>/{k}</code>" for k, _ in ADMIN_DISABLEABLE)
            await message.reply(
                f"🚦 <b>{_sc('DISABLEABLE COMMANDS & PROCESSES')}</b>\n"
                f"<blockquote><b>{_sc('Member Commands')}:</b>\n{m_list}</blockquote>\n"
                f"<blockquote><b>{_sc('Admin Processes (Owner Only)')}:</b>\n{a_list}</blockquote>",
                parse_mode="HTML",
            )

        @r.callback_query(F.data.startswith("sdis:"))
        async def cb_disable_panel(callback: CallbackQuery, bot: Bot):
            if not callback.message or not callback.from_user:
                return
            chat_id = callback.message.chat.id
            uid = callback.from_user.id
            if not await self.is_approved_admin(bot, chat_id, uid):
                await callback.answer("Admins only.", show_alert=True)
                return

            parts = callback.data.split(":")
            act = parts[1] if len(parts) > 1 else ""

            if act == "close":
                try:
                    await callback.message.delete()
                except Exception:
                    pass
                await callback.answer()
                return

            if act == "tab":
                tab = parts[2] if len(parts) > 2 else "member"
                text, kb = await self.build_panel(chat_id, tab)
                try:
                    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
                except Exception:
                    pass
                await callback.answer()
                return

            if act == "alloff":
                tab = parts[2] if len(parts) > 2 else "member"
                await self.db.set_many_cmds_disabled(chat_id, list(MEMBER_CMD_SET), True, uid)
                self.invalidate(chat_id)
                text, kb = await self.build_panel(chat_id, tab, notice="Disabled all member commands.")
                try:
                    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
                except Exception:
                    pass
                await callback.answer("Member commands disabled.")
                return

            if act == "allon":
                tab = parts[2] if len(parts) > 2 else "member"
                if await self.is_owner(bot, chat_id, uid):
                    await self.db.clear_disabled_cmds(chat_id)
                else:
                    await self.db.set_many_cmds_disabled(chat_id, list(MEMBER_CMD_SET), False, uid)
                self.invalidate(chat_id)
                text, kb = await self.build_panel(chat_id, tab, notice="Commands enabled.")
                try:
                    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
                except Exception:
                    pass
                await callback.answer("Enabled!")
                return

            if act == "t" and len(parts) == 4:
                tab, cmd = parts[2], parts[3]
                if cmd not in ALL_DISABLEABLE_SET:
                    await callback.answer()
                    return
                if cmd in ADMIN_CMD_SET and not await self.is_owner(bot, chat_id, uid):
                    await callback.answer("Only the group owner can toggle admin processes.", show_alert=True)
                    return
                cur = await self.get_disabled(chat_id)
                new_off = cmd not in cur
                await self.db.set_cmd_disabled(chat_id, cmd, new_off, uid)
                self.invalidate(chat_id)
                text, kb = await self.build_panel(chat_id, tab, notice=f"/{cmd} {'disabled' if new_off else 'enabled'}.")
                try:
                    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
                except Exception:
                    pass
                await callback.answer(f"/{cmd} {'OFF' if new_off else 'ON'}")


class DisabledCommandMiddleware(BaseMiddleware):
    def __init__(self, mgr: SentinelDisableManager):
        self.mgr = mgr

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not isinstance(event, Message) or event.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
            return await handler(event, data)

        await self.mgr.touch_chat(event)

        if not event.from_user or event.from_user.is_bot:
            return await handler(event, data)

        if event.reply_to_message and event.reply_to_message.from_user and not event.reply_to_message.from_user.is_bot:
            try:
                await self.mgr.db.record_reply_interaction(
                    event.chat.id,
                    event.from_user.id,
                    event.reply_to_message.from_user.id,
                    event.reply_to_message.from_user.full_name,
                )
            except Exception:
                pass

        raw_text = (event.text or "").strip()
        if not raw_text:
            return await handler(event, data)

        canonical = ""
        if raw_text.startswith("/"):
            token = raw_text.split()[0].lstrip("/").split("@")[0].lower()
            if token in NEVER_DISABLEABLE:
                return await handler(event, data)
            canonical = CMD_ALIASES.get(token, token)
        elif raw_text.lower() in ("rep list", "replist"):
            canonical = "replist"
        elif ADMIN_PING_RE.search(raw_text):
            canonical = "report"

        if not canonical or canonical not in ALL_DISABLEABLE_SET:
            return await handler(event, data)

        disabled = await self.mgr.get_disabled(event.chat.id)
        if canonical not in disabled:
            return await handler(event, data)

        bot: Bot = data["bot"]
        chat_id = event.chat.id
        uid = event.from_user.id

        if canonical in MEMBER_CMD_SET:
            if await self.mgr.is_tg_admin(bot, chat_id, uid) or await self.mgr.is_approved_admin(bot, chat_id, uid):
                return await handler(event, data)
            return None

        if canonical in ADMIN_CMD_SET:
            if await self.mgr.is_owner(bot, chat_id, uid):
                return await handler(event, data)
            try:
                notice = await event.reply(f"🔴 <code>/{html.escape(canonical)}</code> is disabled in this group.", parse_mode="HTML")

                async def _clr(m: Message):
                    await asyncio.sleep(4)
                    try:
                        await m.delete()
                    except Exception:
                        pass

                asyncio.create_task(_clr(notice))
            except Exception:
                pass
            return None

        return await handler(event, data)
