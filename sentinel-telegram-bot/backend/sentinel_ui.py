import asyncio
import contextvars
import html
import logging
import re
import time
from typing import Any, Awaitable, Callable, Optional

from aiogram import Bot, F, Routerimport asyncio
import contextvars
import html
import logging
import re
import time
from typing import Any, Awaitable, Callable, Optional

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

# =========================================================
# COMMAND ALIAS GROUPS (Shared Custom Message & Buttons)
# =========================================================
COMMAND_ALIASES: dict[str, str] = {
    "ban": "ban",
    "dban": "ban",
    "tban": "ban",
    "sban": "ban",
    "unban": "unban",
    "mute": "mute",
    "dmute": "mute",
    "tmute": "mute",
    "smute": "mute",
    "unmute": "unmute",
    "warn": "warn",
    "dwarn": "warn",
    "swarn": "warn",
    "kick": "kick",
    "dkick": "kick",
    "skick": "kick",
    "info": "info",
    "id": "info",
    "whois": "info",
    "welcome": "welcome",
    "goodbye": "goodbye",
    "bye": "goodbye",
    "rules": "rules",
    "help": "help",
}


def resolve_command_alias(cmd_name: str) -> str:
    clean = re.sub(r"[^a-z0-9_]", "", (cmd_name or "").strip().lower().lstrip("/").split("@")[0])[:32]
    return COMMAND_ALIASES.get(clean, clean)


# =========================================================
# TWO-TIER EMOJI ARCHITECTURE
# Tier 1 (Expressive): Headers, alerts, custom admin messages
# Tier 2 (Outline):    Tree metadata rows & inline buttons
# =========================================================
PREM_PACKS = [
    "ZEROX_660_by_TgEmodziBot",
    "AmeyEmoji_by_fStikBot",
    "MajorVerification",
    "Moonmurf",
]

OUTLINE_PACKS = [
    "st_icons_v2_by_salesbot",
]

PREM_OVERRIDES: dict[str, str] = {}
OUTLINE_OVERRIDES: dict[str, str] = {}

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
    "📝": ("📝", "📋", "💬", "📌"),
    "💎": ("💎", "⭐", "✨"),
    "🔗": ("🔗", "🌐", "↗", "➡"),
    "💬": ("💬", "📩", "✉", "📝"),
    "📌": ("📌", "📍", "🔖", "⭐"),
}

BUTTON_KEYWORD_ICONS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("remove warn", "unwarn"), "➖"),
    (("unmute",), "🔊"),
    (("mute",), "🔇"),
    (("unban",), "✅"),
    (("ban", "kick", "fban"), "🚫"),
    (("warn",), "⚠"),
    (("unapprove", "demote"), "✖"),
    (("approve", "verify", "confirm", "enable", "accept"), "✅"),
    (("unlock",), "🔓"),
    (("lock",), "🔒"),
    (("delete", "clear", "trash"), "🗑"),
    (("close", "dismiss", "cancel"), "✖"),
    (("panel", "studio", "settings", "manage", "mini app"), "⚙"),
    (("rank", "board", "top", "leaderboard"), "🏆"),
    (("rules", "guide", "info", "help"), "📝"),
    (("join", "channel", "group", "link", "website", "open"), "🔗"),
)

PREM_MAP: dict[str, str] = {}
OUTLINE_MAP: dict[str, str] = {}
EMOJI_MAP: dict[str, str] = {}

_EMOJI_RE: Optional[re.Pattern] = None
_HTML_OR_EMOJI_RE: Optional[re.Pattern] = None

_TARGET_ID_PATTERNS = (
    re.compile(r'tg://user\?id=(\d{5,15})'),
    re.compile(r'<code>(\d{5,15})</code>'),
    re.compile(r'\bID[:\s#]+(\d{5,15})\b', re.IGNORECASE),
)

_ERROR_SKIP_PHRASES = (
    "only group admins",
    "admins only",
    "admin permissions required",
    "reply to a user",
    "reply to someone",
    "specify a user",
    "cannot ban",
    "can't ban",
    "cannot mute",
    "can't mute",
    "cannot kick",
    "can't kick",
    "cannot warn",
    "can't warn",
    "not enough rights",
    "missing permission",
    "usage:",
)

# Secondary Log Group & Live /changes hooks
LogForwarderFn = Callable[[Bot, TelegramMethod[Any], Any], Awaitable[None]]
ChangesProviderFn = Callable[[int, str], Optional[dict[str, Any]]]

_LOG_FORWARDER: Optional[LogForwarderFn] = None
_CHANGES_PROVIDER: Optional[ChangesProviderFn] = None

_IN_LOG_FORWARD: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "sentinel_in_log_forward", default=False
)
_COMMAND_CTX: contextvars.ContextVar[Optional[dict[str, Any]]] = contextvars.ContextVar(
    "sentinel_command_ctx", default=None
)


def register_log_forwarder(fn: Optional[LogForwarderFn]) -> None:
    global _LOG_FORWARDER
    _LOG_FORWARDER = fn


def register_changes_provider(fn: Optional[ChangesProviderFn]) -> None:
    global _CHANGES_PROVIDER
    _CHANGES_PROVIDER = fn


def set_command_context(ctx: Optional[dict[str, Any]]) -> contextvars.Token:
    return _COMMAND_CTX.set(ctx)


def reset_command_context(token: contextvars.Token) -> None:
    _COMMAND_CTX.reset(token)


def is_in_log_forward() -> bool:
    return _IN_LOG_FORWARD.get()


def _norm(e: str) -> str:
    return (e or "").replace("\ufe0f", "").strip()


def _supports_button_styles() -> bool:
    fields = getattr(InlineKeyboardButton, "model_fields", {})
    return "style" in fields and "icon_custom_emoji_id" in fields


async def _load_pack_list(bot: Bot, packs: list[str], target: dict[str, str]) -> int:
    loaded = 0
    for pack_name in packs:
        try:
            ss = await bot.get_sticker_set(pack_name)
            loaded += 1
            for s in ss.stickers:
                cid = getattr(s, "custom_emoji_id", None)
                em = _norm(getattr(s, "emoji", "") or "")
                if cid and em and em not in target:
                    target[em] = str(cid)
        except Exception as e:
            log.warning("Could not load emoji pack %s: %s", pack_name, e)
    return loaded


async def load_custom_emojis(bot: Bot) -> int:
    global _EMOJI_RE, _HTML_OR_EMOJI_RE
    PREM_MAP.clear()
    OUTLINE_MAP.clear()
    EMOJI_MAP.clear()

    for k, cid in PREM_OVERRIDES.items():
        if _norm(k) and cid:
            PREM_MAP[_norm(k)] = str(cid)
    for k, cid in OUTLINE_OVERRIDES.items():
        if _norm(k) and cid:
            OUTLINE_MAP[_norm(k)] = str(cid)

    loaded_prem = await _load_pack_list(bot, PREM_PACKS, PREM_MAP)
    loaded_out = await _load_pack_list(bot, OUTLINE_PACKS, OUTLINE_MAP)

    EMOJI_MAP.update(OUTLINE_MAP)
    EMOJI_MAP.update(PREM_MAP)

    if EMOJI_MAP:
        variants = [re.escape(k) + "\ufe0f?" for k in EMOJI_MAP]
        variants.sort(key=len, reverse=True)
        joined = "|".join(variants)
        _EMOJI_RE = re.compile(joined)
        _HTML_OR_EMOJI_RE = re.compile(
            rf"(<tg-emoji\b[^>]*>.*?</tg-emoji>|<[^>]+>)|({joined})",
            re.DOTALL,
        )

    total_packs = len(PREM_PACKS) + len(OUTLINE_PACKS)
    log.info(
        "Loaded Two-Tier Emojis (%d prem, %d outline, %d unique) from %d/%d packs. Native buttons: %s",
        len(PREM_MAP),
        len(OUTLINE_MAP),
        len(EMOJI_MAP),
        loaded_prem + loaded_out,
        total_packs,
        "ENABLED" if _supports_button_styles() else "DISABLED (upgrade aiogram>=3.25.0)",
    )
    return len(EMOJI_MAP)


def get_emoji_id(emoji: str, *, tier: str = "prem") -> Optional[str]:
    nk = _norm(emoji)
    if not nk:
        return None
    primary = OUTLINE_MAP if tier == "outline" else PREM_MAP
    secondary = PREM_MAP if tier == "outline" else OUTLINE_MAP
    if nk in primary:
        return primary[nk]
    for alt in EMOJI_FALLBACKS.get(nk, ()):
        cid = primary.get(_norm(alt))
        if cid:
            return cid
    if nk in secondary:
        return secondary[nk]
    for alt in EMOJI_FALLBACKS.get(nk, ()):
        cid = secondary.get(_norm(alt))
        if cid:
            return cid
    return None


def ce(emoji: str, *, tier: str = "prem") -> str:
    cid = get_emoji_id(emoji, tier=tier)
    if cid:
        return f'<tg-emoji emoji-id="{cid}">{emoji}</tg-emoji>'
    return emoji


def emojify_html(text: str, *, tier: str = "prem") -> str:
    if not text or not _HTML_OR_EMOJI_RE:
        return text

    def _sub(m: re.Match) -> str:
        if m.group(1):
            return m.group(1)
        raw = m.group(2)
        cid = get_emoji_id(raw, tier=tier)
        if not cid:
            return raw
        return f'<tg-emoji emoji-id="{cid}">{raw}</tg-emoji>'

    return _HTML_OR_EMOJI_RE.sub(_sub, text)


def _render_cmd_template(template: str, ctx: dict[str, Any]) -> str:
    uid = ctx.get("user_id") or 0
    first = html.escape(str(ctx.get("first_name") or "Member"))
    full = html.escape(str(ctx.get("full_name") or first))
    chat_title = html.escape(str(ctx.get("chat_title") or "this group"))
    admin_name = html.escape(str(ctx.get("admin_name") or "Admin"))
    mention = f'<a href="tg://user?id={uid}">{full}</a>' if uid else full
    username = ctx.get("username")
    handle = f"@{html.escape(str(username))}" if username else mention

    out = template
    for k, v in (
        ("{mention}", mention),
        ("{first_name}", first),
        ("{name}", full),
        ("{user}", mention),
        ("{username}", handle),
        ("{chat}", chat_title),
        ("{admin}", admin_name),
        ("{id}", str(uid)),
    ):
        out = out.replace(k, v)
    return emojify_html(out, tier="prem")


def _infer_button_style(label: str) -> Optional[str]:
    low = label.lower()
    if any(w in low for w in ("unban", "unmute", "approve", "enable", "confirm", "verify", "accept")):
        return "success"
    if any(w in low for w in ("ban", "kick", "delete", "clear", "demote", "unapprove", "unlock all", "unlock everything")):
        return "danger"
    if any(w in low for w in ("remove warn", "unwarn", "warn", "panel", "mini app", "open", "save", "sync", "rank")):
        return "primary"
    return None


def _infer_button_icon(label: str) -> Optional[str]:
    low = label.lower()
    for keys, em in BUTTON_KEYWORD_ICONS:
        if any(k in low for k in keys):
            return get_emoji_id(em, tier="outline")
    return None


def styled_button(
    text: str,
    *,
    emoji: Optional[str] = None,
    style: Optional[str] = None,
    **kwargs: Any,
) -> InlineKeyboardButton:
    icon_id = get_emoji_id(emoji, tier="outline") if emoji else _infer_button_icon(text)
    clean_style = style if style in {"primary", "success", "danger"} else None

    if _supports_button_styles():
        if icon_id:
            kwargs["icon_custom_emoji_id"] = icon_id
        if clean_style:
            kwargs["style"] = clean_style
    elif emoji and not text.startswith(emoji):
        text = f"{emoji} {text}"
    return InlineKeyboardButton(text=text, **kwargs)


def build_custom_keyboard(
    buttons: list[dict[str, Any]],
    *,
    chat_id: int = 0,
    scope: str = "dm",
) -> Optional[InlineKeyboardMarkup]:
    if not buttons:
        return None

    rows_map: dict[int, list[InlineKeyboardButton]] = {}
    for idx, spec in enumerate(buttons[:12]):
        label = str(spec.get("text") or "").strip()[:48]
        if not label:
            continue
        btype = str(spec.get("type") or "url").lower()
        val = str(spec.get("value") or "").strip()
        style = str(spec.get("style") or "default").lower()
        emoji = str(spec.get("emoji") or "").strip() or None
        row_idx = int(spec.get("row", idx // 2))

        if btype == "url":
            if not re.match(r"^(https?://|tg://)", val, re.IGNORECASE):
                continue
            btn = styled_button(
                label,
                emoji=emoji or "🔗",
                style=None if style == "default" else style,
                url=val,
            )
        else:
            btn = styled_button(
                label,
                emoji=emoji or "💬",
                style=None if style == "default" else style,
                callback_data=f"cbtn:{scope}:{chat_id}:{idx}",
            )
        rows_map.setdefault(row_idx, []).append(btn)

    keyboard = [rows_map[k] for k in sorted(rows_map) if rows_map[k]]
    return InlineKeyboardMarkup(inline_keyboard=keyboard) if keyboard else None


def _enhance_markup(markup: Any) -> Any:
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
                        cid = get_emoji_id(m.group(0), tier="outline")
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
# CONTEXTUAL ACTION KEYBOARDS
# =========================================================
def mod_action_keyboard(target_id: int, *, show_remove_warn: bool = True) -> InlineKeyboardMarkup:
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


def _is_error_reply(text: str) -> bool:
    plain = re.sub(r"<[^>]+>", " ", text or "").lower()
    return any(p in plain for p in _ERROR_SKIP_PHRASES)


def _infer_contextual_markup(text: str, bot_id: Optional[int]) -> Optional[InlineKeyboardMarkup]:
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


async def _run_log_forward_safe(bot: Bot, method: TelegramMethod[Any], result: Any) -> None:
    if not _LOG_FORWARDER:
        return
    token = _IN_LOG_FORWARD.set(True)
    try:
        await _LOG_FORWARDER(bot, method, result)
    except Exception as e:
        log.debug("Secondary log forward skipped: %s", e)
    finally:
        _IN_LOG_FORWARD.reset(token)


class SentinelUIMiddleware(BaseRequestMiddleware):
    """Applies live /changes overrides, Two-Tier Emojis, colored outline buttons & Log forwarding."""

    _TEXT_METHODS = (SendMessage, EditMessageText)
    _CAPTION_METHODS = (SendPhoto, SendDocument, SendAnimation, SendVideo, EditMessageCaption)
    _SEND_METHODS = (SendMessage, SendPhoto, SendDocument, SendAnimation, SendVideo)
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

        chat_id = getattr(method, "chat_id", None)
        raw_text = getattr(method, "text", None) or getattr(method, "caption", None) or ""

        # 0. Lookup active /changes override (with alias resolution: /dban -> ban, etc.)
        cmd_ctx = _COMMAND_CTX.get()
        cur_cmd = resolve_command_alias(cmd_ctx.get("cmd", "")) if cmd_ctx else ""
        custom_cfg = None
        if (
            _CHANGES_PROVIDER is not None
            and cur_cmd
            and cur_cmd not in {"changes", "change"}
            and isinstance(chat_id, int)
            and chat_id < 0
            and not _IN_LOG_FORWARD.get()
            and isinstance(method, self._SEND_METHODS)
            and not _is_error_reply(raw_text)
        ):
            try:
                cfg = _CHANGES_PROVIDER(chat_id, cur_cmd)
                if cfg and cfg.get("enabled", True):
                    custom_cfg = cfg
            except Exception:
                custom_cfg = None

        # 1. Custom /changes message override (if non-empty; blank keeps built-in preset!)
        custom_msg = (custom_cfg.get("message_html") or "").strip() if custom_cfg else ""
        if custom_msg and isinstance(method, SendMessage):
            updates["text"] = _render_cmd_template(custom_msg, cmd_ctx or {})
            updates["parse_mode"] = ParseMode.HTML
            if getattr(method, "entities", None):
                updates["entities"] = None
        elif custom_msg and isinstance(method, (SendPhoto, SendDocument, SendAnimation, SendVideo)):
            updates["caption"] = _render_cmd_template(custom_msg, cmd_ctx or {})
            updates["parse_mode"] = ParseMode.HTML
            if getattr(method, "caption_entities", None):
                updates["caption_entities"] = None
        elif is_html and EMOJI_MAP:
            if isinstance(method, self._TEXT_METHODS):
                if getattr(method, "text", None) and not getattr(method, "entities", None):
                    new_txt = emojify_html(method.text, tier="prem")
                    if new_txt != method.text:
                        updates["text"] = new_txt
            elif isinstance(method, self._CAPTION_METHODS):
                if getattr(method, "caption", None) and not getattr(method, "caption_entities", None):
                    new_cap = emojify_html(method.caption, tier="prem")
                    if new_cap != method.caption:
                        updates["caption"] = new_cap

        # 2. Contextual action bar & outline-icon button styling
        rm = getattr(method, "reply_markup", None)
        if isinstance(method, SendMessage) and rm is None and _is_group_chat(chat_id):
            inferred_rm = _infer_contextual_markup(raw_text, getattr(bot, "id", None))
            if inferred_rm is not None:
                updates["reply_markup"] = inferred_rm
        elif isinstance(method, self._MARKUP_METHODS) and isinstance(rm, InlineKeyboardMarkup):
            new_rm = _enhance_markup(rm)
            if new_rm is not rm:
                updates["reply_markup"] = new_rm

        # 2b. Append saved /changes colored buttons beneath the command reply
        if custom_cfg and custom_cfg.get("buttons"):
            custom_kb = build_custom_keyboard(
                custom_cfg["buttons"], chat_id=chat_id, scope=f"cmd_{cur_cmd}"
            )
            if custom_kb:
                base_rm = updates.get("reply_markup", rm)
                if isinstance(base_rm, InlineKeyboardMarkup):
                    updates["reply_markup"] = InlineKeyboardMarkup(
                        inline_keyboard=list(base_rm.inline_keyboard) + list(custom_kb.inline_keyboard)
                    )
                else:
                    updates["reply_markup"] = custom_kb

        patched = method.model_copy(update=updates) if updates else method
        try:
            result = await make_request(bot, patched)
        except TelegramBadRequest as e:
            err = str(e).lower()
            if updates and any(k in err for k in ("custom_emoji", "emoji", "button", "style", "can't parse entities")):
                log.warning("SentinelUI fallback retry (%s): %s", type(method).__name__, e)
                result = await make_request(bot, method)
            else:
                raise

        # 3. Non-blocking Secondary Log Group forwarding (anti-loop protected)
        if (
            _LOG_FORWARDER is not None
            and not _IN_LOG_FORWARD.get()
            and isinstance(method, self._SEND_METHODS)
            and _is_group_chat(chat_id)
        ):
            asyncio.create_task(_run_log_forward_safe(bot, patched, result))

        return result


# =========================================================
# TWO-TIER MODERATION CARD FORMATTER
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
        f"{ce(title_emoji, tier='prem')} <b>{html.escape(title)}</b>{bar}",
        f"┌ {ce('👤', tier='outline')} {mention} <code>{target_id}</code>",
    ]
    if reason:
        lines.append(f"├ {ce('📝', tier='outline')} {html.escape(reason)}")
    lines.append(f"└ {ce('💎', tier='outline')} By: {safe_actor}")
    return "\n".join(lines)


# =========================================================
# ONE-TAP MOD ACTION CALLBACK ROUTER (smod:*)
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
                    f"{ce('🔓', tier='prem')} <b>Unlocked all group locks</b>\n└ {ce('💎', tier='outline')} By: {html.escape(actor.full_name)}",
                    parse_mode=ParseMode.HTML,
                )
                return await cb.answer("All locks cleared.")
            return await cb.answer("Use /unlock all or Mini App Studio.", show_alert=True)

        if not uid:
            return await cb.answer("Invalid target.", show_alert=True)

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
                ok, _ = await _call_db_first(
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
                _, count = await _call_db_first(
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

# =========================================================
# TWO-TIER EMOJI ARCHITECTURE
# Tier 1 (Expressive): Headers, alerts, custom admin messages
# Tier 2 (Outline):    Tree metadata rows & inline buttons
# =========================================================
PREM_PACKS = [
    "ZEROX_660_by_TgEmodziBot",
    "AmeyEmoji_by_fStikBot",
    "MajorVerification",
    "Moonmurf",
]

OUTLINE_PACKS = [
    "st_icons_v2_by_salesbot",
]

# Optional manual pins: {"🔇": "5368324170671202286"}
PREM_OVERRIDES: dict[str, str] = {}
OUTLINE_OVERRIDES: dict[str, str] = {}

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
    "📝": ("📝", "📋", "💬", "📌"),
    "💎": ("💎", "⭐", "✨"),
    "🔗": ("🔗", "🌐", "↗", "➡"),
    "💬": ("💬", "📩", "✉", "📝"),
    "📌": ("📌", "📍", "🔖", "⭐"),
}

BUTTON_KEYWORD_ICONS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("remove warn", "unwarn"), "➖"),
    (("unmute",), "🔊"),
    (("mute",), "🔇"),
    (("unban",), "✅"),
    (("ban", "kick", "fban"), "🚫"),
    (("warn",), "⚠"),
    (("unapprove", "demote"), "✖"),
    (("approve", "verify", "confirm", "enable", "accept"), "✅"),
    (("unlock",), "🔓"),
    (("lock",), "🔒"),
    (("delete", "clear", "trash"), "🗑"),
    (("close", "dismiss", "cancel"), "✖"),
    (("panel", "studio", "settings", "manage", "mini app"), "⚙"),
    (("rank", "board", "top", "leaderboard"), "🏆"),
    (("rules", "guide", "info", "help"), "📝"),
    (("join", "channel", "group", "link", "website", "open"), "🔗"),
)

PREM_MAP: dict[str, str] = {}
OUTLINE_MAP: dict[str, str] = {}
EMOJI_MAP: dict[str, str] = {}  # Combined union for backward compatibility

_EMOJI_RE: Optional[re.Pattern] = None
_HTML_OR_EMOJI_RE: Optional[re.Pattern] = None

_TARGET_ID_PATTERNS = (
    re.compile(r'tg://user\?id=(\d{5,15})'),
    re.compile(r'<code>(\d{5,15})</code>'),
    re.compile(r'\bID[:\s#]+(\d{5,15})\b', re.IGNORECASE),
)

# Secondary Log Group hook (wired by sentinel_features.py)
LogForwarderFn = Callable[[Bot, TelegramMethod[Any], Any], Awaitable[None]]
_LOG_FORWARDER: Optional[LogForwarderFn] = None
_IN_LOG_FORWARD: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "sentinel_in_log_forward", default=False
)


def register_log_forwarder(fn: Optional[LogForwarderFn]) -> None:
    """Register the async Secondary Log Group forwarder called after group sends."""
    global _LOG_FORWARDER
    _LOG_FORWARDER = fn


def is_in_log_forward() -> bool:
    return _IN_LOG_FORWARD.get()


def _norm(e: str) -> str:
    return (e or "").replace("\ufe0f", "").strip()


def _supports_button_styles() -> bool:
    fields = getattr(InlineKeyboardButton, "model_fields", {})
    return "style" in fields and "icon_custom_emoji_id" in fields


async def _load_pack_list(bot: Bot, packs: list[str], target: dict[str, str]) -> int:
    loaded = 0
    for pack_name in packs:
        try:
            ss = await bot.get_sticker_set(pack_name)
            loaded += 1
            for s in ss.stickers:
                cid = getattr(s, "custom_emoji_id", None)
                em = _norm(getattr(s, "emoji", "") or "")
                if cid and em and em not in target:
                    target[em] = str(cid)
        except Exception as e:
            log.warning("Could not load emoji pack %s: %s", pack_name, e)
    return loaded


async def load_custom_emojis(bot: Bot) -> int:
    """Load expressive premium packs and monochrome outline packs into separate tiers."""
    global _EMOJI_RE, _HTML_OR_EMOJI_RE
    PREM_MAP.clear()
    OUTLINE_MAP.clear()
    EMOJI_MAP.clear()

    for k, cid in PREM_OVERRIDES.items():
        if _norm(k) and cid:
            PREM_MAP[_norm(k)] = str(cid)
    for k, cid in OUTLINE_OVERRIDES.items():
        if _norm(k) and cid:
            OUTLINE_MAP[_norm(k)] = str(cid)

    loaded_prem = await _load_pack_list(bot, PREM_PACKS, PREM_MAP)
    loaded_out = await _load_pack_list(bot, OUTLINE_PACKS, OUTLINE_MAP)

    # Combined map prioritizes expressive for general text, filling gaps with outline
    EMOJI_MAP.update(OUTLINE_MAP)
    EMOJI_MAP.update(PREM_MAP)

    if EMOJI_MAP:
        variants = [re.escape(k) + "\ufe0f?" for k in EMOJI_MAP]
        variants.sort(key=len, reverse=True)
        joined = "|".join(variants)
        _EMOJI_RE = re.compile(joined)
        _HTML_OR_EMOJI_RE = re.compile(
            rf"(<tg-emoji\b[^>]*>.*?</tg-emoji>|<[^>]+>)|({joined})",
            re.DOTALL,
        )

    total_packs = len(PREM_PACKS) + len(OUTLINE_PACKS)
    log.info(
        "Loaded Two-Tier Emojis (%d prem, %d outline, %d unique) from %d/%d packs. Native buttons: %s",
        len(PREM_MAP),
        len(OUTLINE_MAP),
        len(EMOJI_MAP),
        loaded_prem + loaded_out,
        total_packs,
        "ENABLED" if _supports_button_styles() else "DISABLED (upgrade aiogram>=3.25.0)",
    )
    return len(EMOJI_MAP)


def get_emoji_id(emoji: str, *, tier: str = "prem") -> Optional[str]:
    """Lookup custom_emoji_id cleanly within the requested visual tier."""
    nk = _norm(emoji)
    if not nk:
        return None

    primary = OUTLINE_MAP if tier == "outline" else PREM_MAP
    secondary = PREM_MAP if tier == "outline" else OUTLINE_MAP

    if nk in primary:
        return primary[nk]
    for alt in EMOJI_FALLBACKS.get(nk, ()):
        cid = primary.get(_norm(alt))
        if cid:
            return cid
    if nk in secondary:
        return secondary[nk]
    for alt in EMOJI_FALLBACKS.get(nk, ()):
        cid = secondary.get(_norm(alt))
        if cid:
            return cid
    return None


def ce(emoji: str, *, tier: str = "prem") -> str:
    """Return <tg-emoji> tag for a standard emoji using the requested visual tier."""
    cid = get_emoji_id(emoji, tier=tier)
    if cid:
        return f'<tg-emoji emoji-id="{cid}">{emoji}</tg-emoji>'
    return emoji


def emojify_html(text: str, *, tier: str = "prem") -> str:
    """Replace standard emojis in HTML text with <tg-emoji> tags without breaking existing tags."""
    if not text or not _HTML_OR_EMOJI_RE:
        return text

    def _sub(m: re.Match) -> str:
        if m.group(1):
            return m.group(1)
        raw = m.group(2)
        cid = get_emoji_id(raw, tier=tier)
        if not cid:
            return raw
        return f'<tg-emoji emoji-id="{cid}">{raw}</tg-emoji>'

    return _HTML_OR_EMOJI_RE.sub(_sub, text)


def _infer_button_style(label: str) -> Optional[str]:
    low = label.lower()
    if any(w in low for w in ("unban", "unmute", "approve", "enable", "confirm", "verify", "accept")):
        return "success"
    if any(w in low for w in ("ban", "kick", "delete", "clear", "demote", "unapprove", "unlock all", "unlock everything")):
        return "danger"
    if any(w in low for w in ("remove warn", "unwarn", "warn", "panel", "mini app", "open", "save", "sync", "rank")):
        return "primary"
    return None


def _infer_button_icon(label: str) -> Optional[str]:
    low = label.lower()
    for keys, em in BUTTON_KEYWORD_ICONS:
        if any(k in low for k in keys):
            return get_emoji_id(em, tier="outline")
    return None


def styled_button(
    text: str,
    *,
    emoji: Optional[str] = None,
    style: Optional[str] = None,
    **kwargs: Any,
) -> InlineKeyboardButton:
    """Create an InlineKeyboardButton with native color style and monochrome outline icon."""
    icon_id = get_emoji_id(emoji, tier="outline") if emoji else _infer_button_icon(text)
    clean_style = style if style in {"primary", "success", "danger"} else None

    if _supports_button_styles():
        if icon_id:
            kwargs["icon_custom_emoji_id"] = icon_id
        if clean_style:
            kwargs["style"] = clean_style
    elif emoji and not text.startswith(emoji):
        text = f"{emoji} {text}"
    return InlineKeyboardButton(text=text, **kwargs)


def build_custom_keyboard(
    buttons: list[dict[str, Any]],
    *,
    chat_id: int = 0,
    scope: str = "dm",
) -> Optional[InlineKeyboardMarkup]:
    """
    Build a styled InlineKeyboardMarkup from saved button specs (shared by DM Greeter & /changes).
    Each button dict:
      {
        "text": "Rules",
        "type": "url" | "popup" | "message",
        "value": "https://t.me/..." or "Message text shown on tap",
        "style": "primary" | "success" | "danger" | "default",
        "emoji": "📌",
        "row": 0
      }
    """
    if not buttons:
        return None

    rows_map: dict[int, list[InlineKeyboardButton]] = {}
    for idx, spec in enumerate(buttons[:12]):
        label = str(spec.get("text") or "").strip()[:48]
        if not label:
            continue
        btype = str(spec.get("type") or "url").lower()
        val = str(spec.get("value") or "").strip()
        style = str(spec.get("style") or "default").lower()
        emoji = str(spec.get("emoji") or "").strip() or None
        row_idx = int(spec.get("row", idx // 2))

        if btype == "url":
            if not re.match(r"^(https?://|tg://)", val, re.IGNORECASE):
                continue
            btn = styled_button(
                label,
                emoji=emoji or "🔗",
                style=None if style == "default" else style,
                url=val,
            )
        else:
            # Normal popup alert or follow-up message handled by sentinel_features.py (cbtn:*)
            btn = styled_button(
                label,
                emoji=emoji or "💬",
                style=None if style == "default" else style,
                callback_data=f"cbtn:{scope}:{chat_id}:{idx}",
            )
        rows_map.setdefault(row_idx, []).append(btn)

    keyboard = [rows_map[k] for k in sorted(rows_map) if rows_map[k]]
    return InlineKeyboardMarkup(inline_keyboard=keyboard) if keyboard else None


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
                        cid = get_emoji_id(m.group(0), tier="outline")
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
# CONTEXTUAL ACTION KEYBOARDS
# =========================================================
def mod_action_keyboard(target_id: int, *, show_remove_warn: bool = True) -> InlineKeyboardMarkup:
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


async def _run_log_forward_safe(bot: Bot, method: TelegramMethod[Any], result: Any) -> None:
    if not _LOG_FORWARDER:
        return
    token = _IN_LOG_FORWARD.set(True)
    try:
        await _LOG_FORWARDER(bot, method, result)
    except Exception as e:
        log.debug("Secondary log forward skipped: %s", e)
    finally:
        _IN_LOG_FORWARD.reset(token)


class SentinelUIMiddleware(BaseRequestMiddleware):
    """Applies Two-Tier Emojis, colored outline buttons, contextual bars & Secondary Log forwarding."""

    _TEXT_METHODS = (SendMessage, EditMessageText)
    _CAPTION_METHODS = (SendPhoto, SendDocument, SendAnimation, SendVideo, EditMessageCaption)
    _SEND_METHODS = (SendMessage, SendPhoto, SendDocument, SendAnimation, SendVideo)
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

        # 1. Two-Tier Emojify: expressive premium emojis in message bodies (preserving existing <tg-emoji>)
        if is_html and EMOJI_MAP:
            if isinstance(method, self._TEXT_METHODS):
                if getattr(method, "text", None) and not getattr(method, "entities", None):
                    new_txt = emojify_html(method.text, tier="prem")
                    if new_txt != method.text:
                        updates["text"] = new_txt
            elif isinstance(method, self._CAPTION_METHODS):
                if getattr(method, "caption", None) and not getattr(method, "caption_entities", None):
                    new_cap = emojify_html(method.caption, tier="prem")
                    if new_cap != method.caption:
                        updates["caption"] = new_cap

        # 2. Contextual action bar & outline-icon button styling
        rm = getattr(method, "reply_markup", None)
        if isinstance(method, SendMessage) and rm is None and _is_group_chat(getattr(method, "chat_id", None)):
            inferred_rm = _infer_contextual_markup(raw_text, getattr(bot, "id", None))
            if inferred_rm is not None:
                updates["reply_markup"] = inferred_rm
        elif isinstance(method, self._MARKUP_METHODS) and isinstance(rm, InlineKeyboardMarkup):
            new_rm = _enhance_markup(rm)
            if new_rm is not rm:
                updates["reply_markup"] = new_rm

        patched = method.model_copy(update=updates) if updates else method
        try:
            result = await make_request(bot, patched)
        except TelegramBadRequest as e:
            err = str(e).lower()
            if updates and any(k in err for k in ("custom_emoji", "emoji", "button", "style", "can't parse entities")):
                log.warning("SentinelUI fallback retry (%s): %s", type(method).__name__, e)
                result = await make_request(bot, method)
            else:
                raise

        # 3. Non-blocking Secondary Log Group forwarding (anti-loop protected)
        if (
            _LOG_FORWARDER is not None
            and not _IN_LOG_FORWARD.get()
            and isinstance(method, self._SEND_METHODS)
            and _is_group_chat(getattr(method, "chat_id", None))
        ):
            asyncio.create_task(_run_log_forward_safe(bot, patched, result))

        return result


# =========================================================
# TWO-TIER MODERATION CARD FORMATTER
# Expressive header emoji + uniform monochrome outline tree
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
        f"{ce(title_emoji, tier='prem')} <b>{html.escape(title)}</b>{bar}",
        f"┌ {ce('👤', tier='outline')} {mention} <code>{target_id}</code>",
    ]
    if reason:
        lines.append(f"├ {ce('📝', tier='outline')} {html.escape(reason)}")
    lines.append(f"└ {ce('💎', tier='outline')} By: {safe_actor}")
    return "\n".join(lines)


# =========================================================
# ONE-TAP MOD ACTION CALLBACK ROUTER (smod:*)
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
                    f"{ce('🔓', tier='prem')} <b>Unlocked all group locks</b>\n└ {ce('💎', tier='outline')} By: {html.escape(actor.full_name)}",
                    parse_mode=ParseMode.HTML,
                )
                return await cb.answer("All locks cleared.")
            return await cb.answer("Use /unlock all or Mini App Studio.", show_alert=True)

        if not uid:
            return await cb.answer("Invalid target.", show_alert=True)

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
                ok, _ = await _call_db_first(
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
                _, count = await _call_db_first(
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
