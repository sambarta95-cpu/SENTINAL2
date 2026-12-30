import html
import logging
import re
from typing import Any, Optional

from aiogram import Bot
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
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

log = logging.getLogger("sentinel.ui")

# Loaded strictly in this order — FIRST match wins for 100% consistency across restarts.
EMOJI_PACKS = [
    "ZEROX_660_by_TgEmodziBot",
    "AmeyEmoji_by_fStikBot",
    "MajorVerification",
    "Moonmurf",
    "st_icons_v2_by_salesbot",
]

# Optional manual pins: {"⚠️": "5368324170671202286"} if you ever want to override a single match
EMOJI_OVERRIDES: dict[str, str] = {}

EMOJI_MAP: dict[str, str] = {}
_EMOJI_RE: Optional[re.Pattern] = None
_HTML_OR_EMOJI_RE: Optional[re.Pattern] = None

# Normalize variation selector-16 so both "⚠" and "⚠️" resolve to the same custom emoji
def _norm(e: str) -> str:
    return (e or "").replace("\ufe0f", "").strip()


async def load_custom_emojis(bot: Bot) -> int:
    """Fetch all configured custom emoji packs once at boot (first match wins)."""
    global _EMOJI_RE, _HTML_OR_EMOJI_RE
    EMOJI_MAP.clear()

    # Apply manual overrides first so they always win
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
        # Match both plain and VS16-suffixed forms, longest sequences first
        variants = []
        for k in EMOJI_MAP:
            variants.append(re.escape(k) + "\ufe0f?")
        variants.sort(key=len, reverse=True)
        joined = "|".join(variants)
        _EMOJI_RE = re.compile(joined)
        # Skip existing <tg-emoji>...</tg-emoji> blocks and any HTML <tags>
        _HTML_OR_EMOJI_RE = re.compile(
            rf"(<tg-emoji\b[^>]*>.*?</tg-emoji>|<[^>]+>)|({joined})",
            re.DOTALL,
        )

    log.info(
        "Loaded %d unique custom emojis from %d/%d packs.",
        len(EMOJI_MAP),
        loaded_packs,
        len(EMOJI_PACKS),
    )
    return len(EMOJI_MAP)


def get_emoji_id(emoji: str) -> Optional[str]:
    return EMOJI_MAP.get(_norm(emoji))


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
            return m.group(1)  # Existing tag or <tg-emoji> block — untouched
        raw = m.group(2)
        cid = EMOJI_MAP.get(_norm(raw))
        if not cid:
            return raw
        return f'<tg-emoji emoji-id="{cid}">{raw}</tg-emoji>'

    return _HTML_OR_EMOJI_RE.sub(_sub, text)


def _infer_button_style(label: str) -> Optional[str]:
    low = label.lower()
    if any(w in low for w in ("ban", "kick", "delete", "clear", "demote", "remove all", "unlock everything")):
        return "danger"
    if any(w in low for w in ("remove warn", "unwarn", "panel", "mini app", "open", "save", "sync", "rank")):
        return "primary"
    if any(w in low for w in ("approve", "unban", "unmute", "enable", "confirm", "verify")):
        return "success"
    return None  # Default dark translucent button (matches "Mute" in screenshot)


def _supports_button_styles() -> bool:
    fields = getattr(InlineKeyboardButton, "model_fields", {})
    return "style" in fields and "icon_custom_emoji_id" in fields


def styled_button(
    text: str,
    *,
    emoji: Optional[str] = None,
    style: Optional[str] = None,
    **kwargs: Any,
) -> InlineKeyboardButton:
    """Create an InlineKeyboardButton with native color style and outline custom emoji icon."""
    icon_id = get_emoji_id(emoji) if emoji else None
    if _supports_button_styles():
        if icon_id:
            kwargs["icon_custom_emoji_id"] = icon_id
        if style in {"primary", "success", "danger"}:
            kwargs["style"] = style
    elif emoji and not text.startswith(emoji):
        text = f"{emoji} {text}"
    return InlineKeyboardButton(text=text, **kwargs)


def _enhance_markup(markup: Any) -> Any:
    """Auto-upgrade existing InlineKeyboardMarkup buttons with custom icons & color styles."""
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

            # Pull leading emoji out into native icon_custom_emoji_id if matched in your 5 packs
            if "icon_custom_emoji_id" not in data and _EMOJI_RE and txt:
                m = _EMOJI_RE.match(txt)
                if m:
                    cid = EMOJI_MAP.get(_norm(m.group(0)))
                    rest = txt[m.end():].lstrip()
                    if cid and rest:
                        data["icon_custom_emoji_id"] = cid
                        data["text"] = rest
                        txt = rest
                        btn_changed = True

            # Auto-apply button color style if not explicitly set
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


class SentinelUIMiddleware(BaseRequestMiddleware):
    """Intercepts outgoing Sentinel messages to apply custom emojis & button styling globally."""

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

        # Determine effective parse mode
        pm = getattr(method, "parse_mode", None)
        if pm is None and getattr(bot, "default", None):
            pm = bot.default.parse_mode
        is_html = str(pm or "").upper() == ParseMode.HTML.value

        # Only emojify built-in HTML messages without explicit raw entities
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

        # Upgrade inline keyboard buttons with custom outline icons & colors
        if isinstance(method, self._MARKUP_METHODS):
            rm = getattr(method, "reply_markup", None)
            if isinstance(rm, InlineKeyboardMarkup):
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
            # Graceful fallback if Telegram rejects custom emoji / button style
            if any(k in err for k in ("custom_emoji", "emoji", "button", "style", "can't parse entities")):
                log.warning("SentinelUI fallback retry (%s): %s", type(method).__name__, e)
                return await make_request(bot, method)
            raise


# =========================================================
# MODERATION CARD LAYOUT HELPERS (Matches Screenshot Style)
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
    """Builds the clean ┌ / └ tree card layout with monospace user ID badge."""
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


def mod_action_keyboard(target_id: int, *, show_remove_warn: bool = True) -> InlineKeyboardMarkup:
    """Matches the exact 3-button colored action bar: Remove warn (primary), Mute, Ban (danger)."""
    row = []
    if show_remove_warn:
        row.append(
            styled_button(
                "Remove warn",
                emoji="➖",
                style="primary",
                callback_data=f"smod:unwarn:{target_id}",
            )
        )
    row.append(
        styled_button(
            "Mute",
            emoji="🔇",
            callback_data=f"smod:mute:{target_id}",
        )
    )
    row.append(
        styled_button(
            "Ban",
            emoji="🚫",
            style="danger",
            callback_data=f"smod:ban:{target_id}",
        )
    )
    return InlineKeyboardMarkup(inline_keyboard=[row])
