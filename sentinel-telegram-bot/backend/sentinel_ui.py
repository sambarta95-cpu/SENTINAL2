import html
import logging
import re
import time
from typing import Any, Optional

from aiogram import Bot, F, Router
from aiogram.client.session.middlewares.base import (
    BaseRequestMiddleware,
    NextRequestMiddlewareType,
)
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import (
    EditMessageCaption,
    EditMessageReplyMarkup,
    EditMessageText,
    SendAnimation,
    SendDocument,
    SendMessage,
    SendPhoto,
    SendVideo,
    TelegramMethod,
)
from aiogram.types import (
    CallbackQuery,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

log = logging.getLogger("sentinel.ui")

# Loaded strictly in this order — FIRST match wins for 100% consistency across restarts.
EMOJI_PACKS = [
    "ZEROX_660_by_TgEmodziBot",
    "AmeyEmoji_by_fStikBot",
    "MajorVerification",
    "Moonmurf",
    "st_icons_v2_by_salesbot",
]

# Optional manual pins: {"🔇": "5368324170671202286"} to lock a specific icon
EMOJI_OVERRIDES: dict[str, str] = {}

# Fallback aliases so buttons always grab an outline icon from your 5 packs
EMOJI_FALLBACKS: dict[str, tuple[str, ...]] = {
    "➖": ("➖", "⛔", "✖", "❌"),
    "🔇": ("🔇", "🔕", "🤐", "🔈"),
    "🔊": ("🔊", "🔔", "✅", "✔"),
    "🚫": ("🚫", "⛔", "🔨", "❌"),
    "⚠": ("⚠", "❗", "🚨", "⚡"),
    "✅": ("✅", "✔", "☑", "👍"),
    "🔓": ("🔓", "🗝", "✅"),
    "🔒": ("🔒", "🛡", "🔐"),
    "🗑": ("🗑", "❌", "✖"),
    "✖": ("✖", "❌", "➖"),
    "⚙": ("⚙", "🎛", "🛠", "💎"),
    "🏆": ("🏆", "👑", "⭐"),
    "👤": ("👤", "👥", "🪪"),
    "💎": ("💎", "⭐", "✨"),
}

# Keyword -> outline emoji icon for buttons that don't already include an emoji
BUTTON_KEYWORD_ICONS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("remove warn", "unwarn"), "➖"),
    (("unmute",), "🔊"),
    (("mute",), "🔇"),
    (("unban",), "✅"),
    (("ban", "kick", "fban"), "🚫"),
    (("warn",), "⚠"),
    (("unapprove", "demote"), "✖"),
    (("approve", "verify", "confirm", "enable"), "✅"),
    (("unlock",), "🔓"),
    (("lock",), "🔒"),
    (("delete", "clear", "trash"), "🗑"),
    (("close", "dismiss", "cancel"), "✖"),
    (("panel", "studio", "settings", "manage", "mini app"), "⚙"),
    (("rank", "board", "top", "leaderboard"), "🏆"),
)

EMOJI_MAP: dict[str, str] = {}
_EMOJI_RE: Optional[re.Pattern] = None
_HTML_OR_EMOJI_RE: Optional[re.Pattern] = None

_TARGET_ID_PATTERNS = (
    re.compile(r'tg://user\?id=(\d{5,15})'),
    re.compile(r'<code>(\d{5,15})</code>'),
    re.compile(r'\bID[:\s#]+(\d{5,15})\b', re.IGNORECASE),
)


def _norm(e: str) -> str:
    return (e or "").replace("\ufe0f", "").strip()


def _supports_button_styles() -> bool:
    fields = getattr(InlineKeyboardButton, "model_fields", {})
    return "style" in fields and "icon_custom_emoji_id" in fields


async def load_custom_emojis(bot: Bot) -> int:
    """Fetch all configured custom emoji packs once at boot (first match wins)."""
    global _EMOJI_RE, _HTML_OR_EMOJI_RE
    EMOJI_MAP.clear()

    for k, cid in EMOJI_OVERRIDES.items():
        nk = _norm(k)
        if nk and cid:
            EMOJI_MAP[nk] = str(cid)

    loaded_packs = 0
    for pack_name in EMOJI_PACKS:
        try:
            ss = await bot.get_sticker_set(pack_name)
            loaded_packs += 1
            for s in ss.stickers:
                cid = getattr(s, "custom_emoji_id", None)
                em = _norm(getattr(s, "emoji", "") or "")
                if cid and em and em not in EMOJI_MAP:
                    EMOJI_MAP[em] = str(cid)
        except Exception as e:
            log.warning("Could not load emoji pack %s: %s", pack_name, e)

    if EMOJI_MAP:
        variants = [re.escape(k) + "\ufe0f?" for k in EMOJI_MAP]
        variants.sort(key=len, reverse=True)
        joined = "|".join(variants)
        _EMOJI_RE = re.compile(joined)
        _HTML_OR_EMOJI_RE = re.compile(
            rf"(<tg-emoji\b[^>]*>.*?</tg-emoji>|<[^>]+>)|({joined})",
            re.DOTALL,
        )

    log.info(
        "Loaded %d unique custom emojis from %d/%d packs. Native colored buttons: %s",
        len(EMOJI_MAP),
        loaded_packs,
        len(EMOJI_PACKS),
        "ENABLED" if _supports_button_styles() else "DISABLED (upgrade aiogram>=3.25.0)",
    )
    return len(EMOJI_MAP)


def get_emoji_id(emoji: str) -> Optional[str]:
    nk = _norm(emoji)
    if nk in EMOJI_MAP:
        return EMOJI_MAP[nk]
    for alt in EMOJI_FALLBACKS.get(nk, ()):
        cid = EMOJI_MAP.get(_norm(alt))
        if cid:
            return cid
    return None


def ce(emoji: str) -> str:
    """Return <tg-emoji> tag for a standard emoji if loaded, else the standard emoji."""
    cid = get_emoji_id(emoji)
    if cid:
        return f'<tg-emoji emoji-id="{cid}">{emoji}</tg-emoji>'
    return emoji


def emojify_html(text: str) -> str:
    """Replace standard emojis in HTML text with custom <tg-emoji> tags safely."""
    if not text or not _HTML_OR_EMOJI_RE:
        return text

    def _sub(m: re.Match) -> str:
        if m.group(1):
            return m.group(1)
        raw = m.group(2)
        cid = EMOJI_MAP.get(_norm(raw))
        if not cid:
            return raw
        return f'<tg-emoji emoji-id="{cid}">{raw}</tg-emoji>'

    return _HTML_OR_EMOJI_RE.sub(_sub, text)


def _infer_button_style(label: str) -> Optional[str]:
    low = label.lower()
    if any(w in low for w in ("unban", "unmute", "approve", "enable", "confirm", "verify")):
        return "success"
    if any(w in low for w in ("ban", "kick", "delete", "clear", "demote", "unapprove", "unlock all", "unlock everything")):
        return "danger"
    if any(w in low for w in ("remove warn", "unwarn", "warn", "panel", "mini app", "open", "save", "sync", "rank")):
        return "primary"
    return None  # Default dark translucent button (matches "Mute")


def _infer_button_icon(label: str) -> Optional[str]:
    low = label.lower()
    for keys, em in BUTTON_KEYWORD_ICONS:
        if any(k in low for k in keys):
            return get_emoji_id(em)
    return None


def styled_button(
    text: str,
    *,
    emoji: Optional[str] = None,
    style: Optional[str] = None,
    **kwargs: Any,
) -> InlineKeyboardButton:
    """Create an InlineKeyboardButton with native color style and outline custom emoji icon."""
    icon_id = get_emoji_id(emoji) if emoji else _infer_button_icon(text)
    if _supports_button_styles():
        if icon_id:
            kwargs["icon_custom_emoji_id"] = icon_id
        if style in {"primary", "success", "danger"}:
            kwargs["style"] = style
    elif emoji and not text.startswith(emoji):
        text = f"{emoji} {text}"
    return InlineKeyboardButton(text=text, **kwargs)


def _enhance_markup(markup: Any) -> Any:
    """Auto-upgrade existing InlineKeyboardMarkup buttons with outline icons & color styles."""
    if not isinstance(markup, InlineKeyboardMarkup) or not _supports_button_styles():
        return markup

    new_rows = []
    changed = False
    for row in markup.inline_keyboard:
        new_row = []
        for btn in row:
            data = btn.model_dump(exclude_none=True)
            txt = data.get("text", "")
            btn_changed = False

            if "icon_custom_emoji_id" not in data and txt:
                cid = None
                if _EMOJI_RE:
                    m = _EMOJI_RE.match(txt)
                    if m:
                        cid = EMOJI_MAP.get(_norm(m.group(0)))
                        rest = txt[m.end():].lstrip()
                        if cid and rest:
                            data["text"] = rest
                            txt = rest
                if not cid:
                    cid = _infer_button_icon(txt)
                if cid:
                    data["icon_custom_emoji_id"] = cid
                    btn_changed = True

            if "style" not in data:
                inferred = _infer_button_style(txt)
                if inferred:
                    data["style"] = inferred
                    btn_changed = True

            if btn_changed:
                changed = True
                try:
                    new_row.append(InlineKeyboardButton.model_validate(data))
                except Exception:
                    new_row.append(btn)
            else:
                new_row.append(btn)
        new_rows.append(new_row)

    return InlineKeyboardMarkup(inline_keyboard=new_rows) if changed else markup


# =========================================================
# CONTEXTUAL ACTION KEYBOARDS (Auto-Attached to Commands)
# =========================================================
def mod_action_keyboard(target_id: int, *, show_remove_warn: bool = True) -> InlineKeyboardMarkup:
    """Matches screenshot bar: Remove warn (primary), Mute (dark), Ban (danger)."""
    row = []
    if show_remove_warn:
        row.append(styled_button("Remove warn", emoji="➖", style="primary", callback_data=f"smod:unwarn:{target_id}"))
    else:
        row.append(styled_button("Warn", emoji="⚠", style="primary", callback_data=f"smod:warn:{target_id}"))
    row.append(styled_button("Mute", emoji="🔇", callback_data=f"smod:mute:{target_id}"))
    row.append(styled_button("Ban", emoji="🚫", style="danger", callback_data=f"smod:ban:{target_id}"))
    return InlineKeyboardMarkup(inline_keyboard=[row])


def muted_action_keyboard(target_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        styled_button("Unmute", emoji="🔊", style="success", callback_data=f"smod:unmute:{target_id}"),
        styled_button("Warn", emoji="⚠", style="primary", callback_data=f"smod:warn:{target_id}"),
        styled_button("Ban", emoji="🚫", style="danger", callback_data=f"smod:ban:{target_id}"),
    ]])


def banned_action_keyboard(target_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        styled_button("Unban", emoji="✅", style="success", callback_data=f"smod:unban:{target_id}"),
        styled_button("Close", emoji="✖", callback_data="smod:close"),
    ]])


def approved_action_keyboard(target_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        styled_button("Unapprove", emoji="✖", style="danger", callback_data=f"smod:unapprove:{target_id}"),
        styled_button("Close", emoji="✖", callback_data="smod:close"),
    ]])


def locks_action_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        styled_button("Unlock all", emoji="🔓", style="danger", callback_data="smod:unlockall"),
        styled_button("Close", emoji="✖", callback_data="smod:close"),
    ]])


def _extract_target_id(text: str, bot_id: Optional[int]) -> Optional[int]:
    for pat in _TARGET_ID_PATTERNS:
        for m in pat.finditer(text):
            uid = int(m.group(1))
            if uid != bot_id:
                return uid
    return None


def _is_group_chat(chat_id: Any) -> bool:
    if isinstance(chat_id, int):
        return chat_id < 0
    if isinstance(chat_id, str):
        return chat_id.startswith("-")
    return False


def _infer_contextual_markup(text: str, bot_id: Optional[int]) -> Optional[InlineKeyboardMarkup]:
    """Infer the right moderation button bar when a command sends a message without buttons."""
    plain = re.sub(r"<[^>]+>", " ", text or "").lower()
    if any(skip in plain for skip in ("removed warning", "warns cleared", "has been unmuted", "has been unbanned", "unlocked all")):
        return None

    uid = _extract_target_id(text or "", bot_id)
    if uid:
        if any(k in plain for k in ("warning", "warned", "warns:", "warn 1", "warn 2", "warn 3", "/3", "/5")):
            return mod_action_keyboard(uid, show_remove_warn=True)
        if any(k in plain for k in ("muted", "silenced", "restricted")):
            return muted_action_keyboard(uid)
        if any(k in plain for k in ("banned", "fban", "fed-banned")):
            return banned_action_keyboard(uid)
        if any(k in plain for k in ("kicked",)):
            return InlineKeyboardMarkup(inline_keyboard=[[
                styled_button("Ban", emoji="🚫", style="danger", callback_data=f"smod:ban:{uid}"),
                styled_button("Close", emoji="✖", callback_data="smod:close"),
            ]])
        if any(k in plain for k in ("approved", "whitelist")) and "unapproved" not in plain:
            return approved_action_keyboard(uid)
        if any(k in plain for k in ("reported", "user info", "member info", "profile")):
            return mod_action_keyboard(uid, show_remove_warn=False)

    if any(k in plain for k in ("active locks", "locked:", "currently locked")):
        return locks_action_keyboard()

    return None


class SentinelUIMiddleware(BaseRequestMiddleware):
    """Globally applies custom emojis, colored buttons, and contextual command action bars."""

    _TEXT_METHODS = (SendMessage, EditMessageText)
    _CAPTION_METHODS = (SendPhoto, SendDocument, SendAnimation, SendVideo, EditMessageCaption)
    _MARKUP_METHODS = (
        SendMessage,
        EditMessageText,
        SendPhoto,
        SendDocument,
        SendAnimation,
        SendVideo,
        EditMessageCaption,
        EditMessageReplyMarkup,
    )

    async def __call__(
        self,
        make_request: NextRequestMiddlewareType,
        bot: Bot,
        method: TelegramMethod[Any],
    ) -> Any:
        updates: dict[str, Any] = {}

        pm = getattr(method, "parse_mode", None)
        if pm is None and getattr(bot, "default", None):
            pm = bot.default.parse_mode
        is_html = str(pm or "").upper() == ParseMode.HTML.value

        raw_text = getattr(method, "text", None) or getattr(method, "caption", None) or ""

        # 1. Auto-emojify built-in HTML messages without raw entities
        if is_html and EMOJI_MAP:
            if isinstance(method, self._TEXT_METHODS):
                if getattr(method, "text", None) and not getattr(method, "entities", None):
                    new_txt = emojify_html(method.text)
                    if new_txt != method.text:
                        updates["text"] = new_txt
            elif isinstance(method, self._CAPTION_METHODS):
                if getattr(method, "caption", None) and not getattr(method, "caption_entities", None):
                    new_cap = emojify_html(method.caption)
                    if new_cap != method.caption:
                        updates["caption"] = new_cap

        # 2. Auto-attach contextual action bar on group command responses that lack buttons
        rm = getattr(method, "reply_markup", None)
        if isinstance(method, SendMessage) and rm is None and _is_group_chat(getattr(method, "chat_id", None)):
            inferred_rm = _infer_contextual_markup(raw_text, getattr(bot, "id", None))
            if inferred_rm is not None:
                updates["reply_markup"] = inferred_rm
        elif isinstance(method, self._MARKUP_METHODS) and isinstance(rm, InlineKeyboardMarkup):
            new_rm = _enhance_markup(rm)
            if new_rm is not rm:
                updates["reply_markup"] = new_rm

        if not updates:
            return await make_request(bot, method)

        patched = method.model_copy(update=updates)
        try:
            return await make_request(bot, patched)
        except TelegramBadRequest as e:
            err = str(e).lower()
            if any(k in err for k in ("custom_emoji", "emoji", "button", "style", "can't parse entities")):
                log.warning("SentinelUI fallback retry (%s): %s", type(method).__name__, e)
                return await make_request(bot, method)
            raise


# =========================================================
# MODERATION CARD FORMATTER (Matches Screenshot Layout)
# =========================================================
def progress_blocks(current: int, maximum: int) -> str:
    cur = max(0, min(current, maximum))
    return "▰" * cur + "▱" * max(0, maximum - cur)


def format_mod_card(
    title: str,
    title_emoji: str,
    target_name: str,
    target_id: int,
    actor_name: str,
    *,
    progress: Optional[tuple[int, int]] = None,
    reason: Optional[str] = None,
) -> str:
    bar = f"  {progress_blocks(*progress)}" if progress else ""
    safe_target = html.escape(target_name or "Member")
    safe_actor = html.escape(actor_name or "Admin")
    mention = f'<a href="tg://user?id={target_id}">{safe_target}</a>'

    lines = [
        f"{ce(title_emoji)} <b>{html.escape(title)}</b>{bar}",
        f"┌ {ce('👤')} {mention} <code>{target_id}</code>",
    ]
    if reason:
        lines.append(f"├ {ce('📝')} {html.escape(reason)}")
    lines.append(f"└ {ce('💎')} By: {safe_actor}")
    return "\n".join(lines)


# =========================================================
# ONE-TAP BUTTON CALLBACK ROUTER (smod:*)
# =========================================================
async def _is_chat_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    try:
        m = await bot.get_chat_member(chat_id, user_id)
        status = getattr(m.status, "value", str(m.status)).lower()
        return status in {"creator", "administrator"}
    except Exception:
        return False


async def _call_db_first(db: Any, names: tuple[str, ...], *args: Any) -> tuple[bool, Any]:
    for name in names:
        fn = getattr(db, name, None)
        if callable(fn):
            try:
                return True, await fn(*args)
            except TypeError:
                continue
    return False, None


def create_mod_actions_router(sentinel_db: Any) -> Router:
    """Handles all smod:* inline action button taps with strict admin checks."""
    router = Router(name="sentinel_ui_actions")

    @router.callback_query(F.data.startswith("smod:"))
    async def handle_smod_callback(cb: CallbackQuery, bot: Bot):
        if not cb.message or not cb.from_user:
            return await cb.answer()

        chat_id = cb.message.chat.id
        actor = cb.from_user
        if not await _is_chat_admin(bot, chat_id, actor.id):
            return await cb.answer("Only group admins can use these controls.", show_alert=True)

        parts = (cb.data or "").split(":")
        action = parts[1] if len(parts) > 1 else ""
        uid = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0

        if action == "close":
            try:
                await cb.message.delete()
            except Exception:
                await cb.message.edit_reply_markup(reply_markup=None)
            return await cb.answer()

        if action == "unlockall":
            ok, _ = await _call_db_first(sentinel_db, ("clear_locks", "unlock_all", "reset_locks"), chat_id)
            if ok:
                await cb.message.edit_text(
                    f"{ce('🔓')} <b>Unlocked all group locks</b>\n└ {ce('💎')} By: {html.escape(actor.full_name)}",
                    parse_mode=ParseMode.HTML,
                )
                return await cb.answer("All locks cleared.")
            return await cb.answer("Use /unlock all or Mini App Studio.", show_alert=True)

        if not uid:
            return await cb.answer("Invalid target.", show_alert=True)

        # Fetch target name cleanly for the updated card
        target_name = f"User {uid}"
        try:
            tm = await bot.get_chat_member(chat_id, uid)
            if tm.user:
                target_name = tm.user.full_name
        except Exception:
            pass

        try:
            if action == "mute":
                await bot.restrict_chat_member(
                    chat_id,
                    uid,
                    permissions=ChatPermissions(can_send_messages=False),
                    until_date=int(time.time()) + 3600,
                )
                await cb.message.edit_text(
                    format_mod_card("Muted (1h)", "🔇", target_name, uid, actor.full_name),
                    parse_mode=ParseMode.HTML,
                    reply_markup=muted_action_keyboard(uid),
                )
                return await cb.answer("Member muted for 1 hour.")

            if action == "unmute":
                await bot.restrict_chat_member(
                    chat_id,
                    uid,
                    permissions=ChatPermissions(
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
                    ),
                )
                await cb.message.edit_text(
                    format_mod_card("Member Unmuted", "🔊", target_name, uid, actor.full_name),
                    parse_mode=ParseMode.HTML,
                )
                return await cb.answer("Member unmuted.")

            if action == "ban":
                await bot.ban_chat_member(chat_id, uid)
                await cb.message.edit_text(
                    format_mod_card("Member Banned", "🚫", target_name, uid, actor.full_name),
                    parse_mode=ParseMode.HTML,
                    reply_markup=banned_action_keyboard(uid),
                )
                return await cb.answer("Member banned.")

            if action == "unban":
                await bot.unban_chat_member(chat_id, uid, only_if_banned=True)
                await cb.message.edit_text(
                    format_mod_card("Member Unbanned", "✅", target_name, uid, actor.full_name),
                    parse_mode=ParseMode.HTML,
                )
                return await cb.answer("Member unbanned.")

            if action == "unwarn":
                ok, res = await _call_db_first(
                    sentinel_db,
                    ("remove_warn", "remove_last_warn", "unwarn", "decrement_warn", "reset_warns", "clear_warns"),
                    chat_id,
                    uid,
                )
                title = "Removed warning" if ok else "Warning dismissed"
                await cb.message.edit_text(
                    format_mod_card(title, "✅", target_name, uid, actor.full_name),
                    parse_mode=ParseMode.HTML,
                )
                return await cb.answer("Warning removed." if ok else "Updated.")

            if action == "warn":
                ok, count = await _call_db_first(
                    sentinel_db,
                    ("add_warn", "warn_user", "increment_warn"),
                    chat_id,
                    uid,
                )
                c_int = count if isinstance(count, int) else 1
                await cb.message.edit_text(
                    format_mod_card(f"Warning {c_int}/3", "⚠", target_name, uid, actor.full_name, progress=(c_int, 3)),
                    parse_mode=ParseMode.HTML,
                    reply_markup=mod_action_keyboard(uid, show_remove_warn=True),
                )
                return await cb.answer("Warning added.")

            if action == "unapprove":
                await _call_db_first(sentinel_db, ("unapprove_user", "remove_approved", "set_approved"), chat_id, uid)
                await cb.message.edit_text(
                    format_mod_card("Approval Removed", "✖", target_name, uid, actor.full_name),
                    parse_mode=ParseMode.HTML,
                )
                return await cb.answer("Removed approval.")

        except TelegramBadRequest as e:
            return await cb.answer(f"Failed: {e.message[:120]}", show_alert=True)

        await cb.answer()

    return router
