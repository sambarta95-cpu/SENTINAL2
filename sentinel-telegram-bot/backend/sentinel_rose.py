import os
import re
import shlex
from datetime import datetime, timedelta, timezone
from typing import Optional
from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.filters import Command
from aiogram.types import ChatMemberUpdated, ChatPermissions, Message
from sentinel_db import SentinelDB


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


class SentinelRoseHandlers:
    def __init__(self, db: SentinelDB):
        self.db = db
        self.router = Router(name="sentinel_rose")
        self.owner_ids = _parse_id_set("OWNER_ID") | _parse_id_set("AUTHORIZED_IDS")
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
        """Owner OR an admin explicitly approved by the owner with /grantadmin."""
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

    def _extract_target(self, message: Message) -> tuple[Optional[int], str, str]:
        """Returns (target_user_id, target_name, remaining_args_text)."""
        raw = (message.text or "").strip()
        parts = raw.split(maxsplit=1)
        rest = parts[1].strip() if len(parts) > 1 else ""

        if message.reply_to_message and message.reply_to_message.from_user:
            u = message.reply_to_message.from_user
            return u.id, u.full_name, rest

        if rest:
            first, *tail = rest.split(maxsplit=1)
            if first.isdigit():
                return int(first), f"User {first}", (tail[0].strip() if tail else "")

        return None, "", rest

    # ---------- RUNTIME CHECKS ON EVERY GROUP MESSAGE ----------
    async def check_incoming_message(self, message: Message, bot: Bot) -> bool:
        """
        Runs federation-ban enforcement, word blacklist, and custom /filter auto-replies.
        Returns True if the message was moderated (deleted/banned) so further handlers stop.
        """
        if not message.from_user or message.from_user.is_bot:
            return False

        chat_id = message.chat.id
        uid = message.from_user.id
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
                        f"🚫 <b>Fed-Banned User Removed:</b> {message.from_user.full_name}\nReason: {fban['reason']}",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
                return True

        if not text or text.startswith("/"):
            return False

        # 2. Word Blacklist (skips group admins, owner-approved admins, and /approve users)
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
                            await bot.send_message(chat_id, f"🔇 <b>{message.from_user.full_name}</b> muted for 1h ({cnt}/{limit} warns).", parse_mode="HTML")
                        except Exception:
                            pass
                    else:
                        await bot.send_message(chat_id, f"⚠️ <b>{message.from_user.full_name}</b> warned ({cnt}/{limit}) for using a blocked word.", parse_mode="HTML")
                elif mode == "mute":
                    try:
                        await bot.restrict_chat_member(
                            chat_id, uid, permissions=ChatPermissions(can_send_messages=False),
                            until_date=datetime.now(timezone.utc) + timedelta(hours=1),
                        )
                        await bot.send_message(chat_id, f"🔇 <b>{message.from_user.full_name}</b> muted for 1h (blacklisted word).", parse_mode="HTML")
                    except Exception:
                        pass
                elif mode == "ban":
                    try:
                        await bot.ban_chat_member(chat_id, uid)
                        await bot.send_message(chat_id, f"🔨 <b>{message.from_user.full_name}</b> banned (blacklisted word).", parse_mode="HTML")
                    except Exception:
                        pass
                return True

        # 3. Custom Word Auto-Reply Filters (/filter)
        filters = await self.db.list_filters(chat_id)
        for flt in filters:
            trig = flt["trigger_word"]
            if re.search(r"(?<!\w)" + re.escape(trig) + r"(?!\w)", text, re.IGNORECASE):
                try:
                    await message.reply(flt["reply_text"])
                except Exception:
                    pass
                break

        return False

    # ---------- REGISTER COMMANDS ----------
    def _register(self) -> None:
        r = self.router
        grp = F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP})

        # Auto-ban f-banned users immediately on join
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
                            f"🚫 Auto-banned fed-banned user <b>{u.full_name}</b>.\nReason: {fban['reason']}",
                            parse_mode="HTML",
                        )
                    except Exception:
                        pass

        # ===== OWNER-ONLY APPROVAL & AI MODERATION TOGGLE =====
        @r.message(Command("grantadmin"), grp)
        async def cmd_grantadmin(message: Message, bot: Bot):
            if not message.from_user or not await self.is_owner(bot, message.chat.id, message.from_user.id):
                await message.reply("Only the group owner can approve admins for Sentinel moderation commands.")
                return
            uid, name, _ = self._extract_target(message)
            if not uid:
                await message.reply("Reply to an admin's message (or pass their user ID): <code>/grantadmin</code>", parse_mode="HTML")
                return
            await self.db.grant_rose_admin(message.chat.id, uid, name, message.from_user.id)
            await message.reply(f"✅ <b>{name}</b> is now owner-approved to use ban, fban, mute, warn, blacklist, and filter commands.", parse_mode="HTML")

        @r.message(Command("revokeadmin"), grp)
        async def cmd_revokeadmin(message: Message, bot: Bot):
            if not message.from_user or not await self.is_owner(bot, message.chat.id, message.from_user.id):
                return
            uid, name, _ = self._extract_target(message)
            if not uid:
                await message.reply("Reply to an admin's message or pass their user ID: <code>/revokeadmin</code>", parse_mode="HTML")
                return
            await self.db.revoke_rose_admin(message.chat.id, uid)
            await message.reply(f"🚫 Revoked owner-approved admin tools from <b>{name}</b>.", parse_mode="HTML")

        @r.message(Command("approvedadmins"), grp)
        async def cmd_approvedadmins(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            rows = await self.db.list_rose_admins(message.chat.id)
            if not rows:
                await message.reply("No owner-approved admins yet. The owner can reply to an admin with <code>/grantadmin</code>.", parse_mode="HTML")
                return
            lines = "\n".join(f"• <b>{x['display_name']}</b> (<code>{x['user_id']}</code>)" for x in rows)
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
            uid, name, reason = self._extract_target(message)
            if not uid:
                await message.reply("Reply to a user or pass their ID: <code>/ban [reason]</code>", parse_mode="HTML")
                return
            if await self.is_tg_admin(bot, message.chat.id, uid):
                await message.reply("Cannot ban a group admin.")
                return
            try:
                await bot.ban_chat_member(message.chat.id, uid)
                await message.reply(f"🔨 Banned <b>{name}</b>" + (f"\nReason: {reason}" if reason else ""), parse_mode="HTML")
            except Exception as e:
                await message.reply(f"Failed to ban: {e}")

        @r.message(Command("unban"), grp)
        async def cmd_unban(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, _ = self._extract_target(message)
            if not uid:
                await message.reply("Usage: reply or <code>/unban &lt;user_id&gt;</code>", parse_mode="HTML")
                return
            try:
                await bot.unban_chat_member(message.chat.id, uid, only_if_banned=True)
                await message.reply(f"✅ Unbanned <b>{name}</b>.", parse_mode="HTML")
            except Exception as e:
                await message.reply(f"Failed to unban: {e}")

        @r.message(Command("kick"), grp)
        async def cmd_kick(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, reason = self._extract_target(message)
            if not uid or await self.is_tg_admin(bot, message.chat.id, uid):
                return
            try:
                await bot.ban_chat_member(message.chat.id, uid)
                await bot.unban_chat_member(message.chat.id, uid)
                await message.reply(f"👢 Kicked <b>{name}</b>" + (f"\nReason: {reason}" if reason else ""), parse_mode="HTML")
            except Exception as e:
                await message.reply(f"Failed to kick: {e}")

        @r.message(Command("mute"), grp)
        async def cmd_mute(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, rest = self._extract_target(message)
            if not uid:
                await message.reply("Reply to a user: <code>/mute [10m|2h|1d] [reason]</code>", parse_mode="HTML")
                return
            if await self.is_tg_admin(bot, message.chat.id, uid):
                await message.reply("Cannot mute a group admin.")
                return
            dur = None
            reason = rest
            if rest:
                first, *tail = rest.split(maxsplit=1)
                parsed = _parse_duration(first)
                if parsed:
                    dur = parsed
                    reason = tail[0].strip() if tail else ""
            until = (datetime.now(timezone.utc) + dur) if dur else None
            try:
                await bot.restrict_chat_member(
                    message.chat.id, uid,
                    permissions=ChatPermissions(can_send_messages=False),
                    until_date=until,
                )
                dur_txt = f" for {rest.split()[0]}" if dur else " permanently"
                await message.reply(f"🔇 Muted <b>{name}</b>{dur_txt}." + (f"\nReason: {reason}" if reason else ""), parse_mode="HTML")
            except Exception as e:
                await message.reply(f"Failed to mute: {e}")

        @r.message(Command("unmute"), grp)
        async def cmd_unmute(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, _ = self._extract_target(message)
            if not uid:
                return
            try:
                await bot.restrict_chat_member(message.chat.id, uid, permissions=UNMUTE_PERMS)
                await message.reply(f"🔊 Unmuted <b>{name}</b>.", parse_mode="HTML")
            except Exception as e:
                await message.reply(f"Failed to unmute: {e}")

        @r.message(Command("warn"), grp)
        async def cmd_warn(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, reason = self._extract_target(message)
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
                    await message.reply(f"🔇 <b>{name}</b> reached {cnt}/{limit} warns and was muted for 1 hour.", parse_mode="HTML")
                except Exception as e:
                    await message.reply(f"Warned ({cnt}/{limit}), mute failed: {e}")
            else:
                await message.reply(f"⚠️ Warned <b>{name}</b> ({cnt}/{limit})." + (f"\nReason: {reason}" if reason else ""), parse_mode="HTML")

        @r.message(Command("resetwarns"), grp)
        async def cmd_resetwarns(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, _ = self._extract_target(message)
            if not uid:
                return
            await self.db.reset_manual_warns(message.chat.id, uid)
            await message.reply(f"✅ Reset warns for <b>{name}</b>.", parse_mode="HTML")

        # ===== FEDERATION BANS (/fban, /unfban, /fbanlist) =====
        @r.message(Command("fban"), grp)
        async def cmd_fban(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, reason = self._extract_target(message)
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
            await message.reply(
                f"🌐 <b>Federated Ban Applied</b>\nUser: <b>{name}</b> (<code>{uid}</code>)\nReason: {reason or 'Federated ban'}",
                parse_mode="HTML",
            )

        @r.message(Command("unfban"), grp)
        async def cmd_unfban(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            uid, name, _ = self._extract_target(message)
            if not uid:
                await message.reply("Usage: reply or <code>/unfban &lt;user_id&gt;</code>", parse_mode="HTML")
                return
            await self.db.remove_fban(uid)
            try:
                await bot.unban_chat_member(message.chat.id, uid, only_if_banned=True)
            except Exception:
                pass
            await message.reply(f"✅ Removed <b>{name}</b> (<code>{uid}</code>) from federation ban list.", parse_mode="HTML")

        @r.message(Command("fbanlist"), grp)
        async def cmd_fbanlist(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            rows = await self.db.list_fbans()
            if not rows:
                await message.reply("No federated bans recorded.")
                return
            lines = "\n".join(f"• <b>{x['display_name']}</b> (<code>{x['user_id']}</code>) — {x['reason']}" for x in rows)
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
            await message.reply(f"🚫 Added <code>{word}</code> to this group's word blacklist.", parse_mode="HTML")

        @r.message(Command("rmblock"), grp)
        async def cmd_rmblock(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) < 2:
                return
            word = parts[1].strip().lower()
            removed = await self.db.remove_blacklist_word(message.chat.id, word)
            await message.reply(f"✅ Removed <code>{word}</code> from blacklist." if removed else f"<code>{word}</code> was not in the blacklist.", parse_mode="HTML")

        @r.message(Command("blacklist"), grp)
        async def cmd_blacklist(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            words = await self.db.list_blacklist_words(message.chat.id)
            st = await self.db.get_chat_settings(message.chat.id)
            if not words:
                await message.reply(f"No blacklisted words yet. Current mode: <b>{st['blacklist_mode']}</b>", parse_mode="HTML")
                return
            listed = ", ".join(f"<code>{w}</code>" for w in words)
            await message.reply(f"🚫 <b>Blacklisted Words</b> (mode: <b>{st['blacklist_mode']}</b>):\n{listed}", parse_mode="HTML")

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
            raw = (message.text or "").split(maxsplit=1)
            arg = raw[1].strip() if len(raw) > 1 else ""
            if not arg:
                await message.reply(
                    "Usage:\n• <code>/filter rules Be respectful!</code>\n• Or reply to a message with <code>/filter rules</code>",
                    parse_mode="HTML",
                )
                return

            if message.reply_to_message and (message.reply_to_message.text or message.reply_to_message.caption):
                trigger = arg.strip('"').strip("'").lower()
                reply_text = (message.reply_to_message.text or message.reply_to_message.caption).strip()
            else:
                try:
                    tokens = shlex.split(arg)
                except ValueError:
                    tokens = arg.split()
                if len(tokens) < 2:
                    await message.reply("Provide both a trigger word and a reply message, e.g. <code>/filter rules Welcome!</code>", parse_mode="HTML")
                    return
                trigger = tokens[0].lower()
                # Preserve exact spacing/newlines in reply text
                idx = arg.lower().find(trigger)
                reply_text = arg[idx + len(trigger):].lstrip(' "\'').strip()

            await self.db.add_filter(message.chat.id, trigger, reply_text, message.from_user.id)
            await message.reply(f"✅ Saved filter for <code>{trigger}</code>.", parse_mode="HTML")

        @r.message(Command("stop"), grp)
        async def cmd_stop_filter(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) < 2:
                return
            trig = parts[1].strip().strip('"').strip("'").lower()
            ok = await self.db.remove_filter(message.chat.id, trig)
            await message.reply(f"✅ Removed filter <code>{trig}</code>." if ok else f"No filter found for <code>{trig}</code>.", parse_mode="HTML")

        @r.message(Command("filters"), grp)
        async def cmd_filters(message: Message):
            rows = await self.db.list_filters(message.chat.id)
            if not rows:
                await message.reply("No custom filters set in this group yet.")
                return
            lines = "\n".join(f"• <code>{x['trigger_word']}</code>" for x in rows)
            await message.reply(f"💬 <b>Active Group Filters:</b>\n{lines}", parse_mode="HTML")

        # ===== PURGE & DELETE (/del, /purge, /spurge) =====
        @r.message(Command("del"), grp)
        async def cmd_del(message: Message, bot: Bot):
            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return
            if not message.reply_to_message:
                await message.reply("Reply to a message with <code>/del</code> to delete it.", parse_mode="HTML")
                return
            for mid in (message.reply_to_message.message_id, message.message_id):
                try:
                    await bot.delete_message(message.chat.id, mid)
                except Exception:
                    pass

        @r.message(Command("purge", "spurge"), grp)
        async def cmd_purge(message: Message, bot: Bot):
            import asyncio

            if not message.from_user or not await self.is_approved_admin(bot, message.chat.id, message.from_user.id):
                return

            parts = (message.text or "").split()
            silent = parts[0].lower().startswith("/spurge")
            count = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None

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

            # Deduplicate and cap at 500 messages per run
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
                try:
                    notice = await bot.send_message(chat_id, "🧹 Purge complete.")

                    async def _cleanup(msg: Message):
                        await asyncio.sleep(3)
                        try:
                            await msg.delete()
                        except Exception:
                            pass

                    asyncio.create_task(_cleanup(notice))
                except Exception:
                    pass
