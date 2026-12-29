import time
from typing import Any, Optional
import aiohttp
from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from sentinel_db import SentinelDB

_SYNC_COOLDOWN: dict[tuple[int, int], float] = {}


def compute_framed_sleek_badge(rank_data: Optional[dict[str, Any]]) -> dict[str, Any]:
    """
    Framed / Sleek auto-tag engine:
      - Leaderboard: 「♕ ᴛᴏᴘ 1」
      - Level:       「★ ʟᴠʟ 54」
      - Streak:      「42 ᴅᴀʏ ↯」
    Awards whichever of the 3 achievements is greatest for the member in this chat.
    Manual /settag labels (tag_locked=True) are always protected.
    """
    if not rank_data:
        return {"tag": "「★ ʟᴠʟ 1」", "source": "level", "locked": False}

    if rank_data.get("tag_locked") and (rank_data.get("manual_tag") or "").strip():
        return {"tag": rank_data["manual_tag"].strip()[:16], "source": "manual", "locked": True}

    rank = int(rank_data.get("rank") or 9999)
    streak = int(rank_data.get("current_streak") or 0)
    streak_rank = int(rank_data.get("streak_rank") or 9999)
    level = int(rank_data.get("level") or 1)

    candidates: list[tuple[float, str, str]] = []
    if 1 <= rank <= 10:
        candidates.append((104.0 - rank * 4.0, f"「♕ ᴛᴏᴘ {rank}」", "leaderboard"))
    if streak >= 3:
        s_score = min(99.0, 56.0 + streak * 1.25 + (20.0 if streak_rank <= 3 else 0.0))
        candidates.append((s_score, f"「{streak} ᴅᴀʏ ↯」", "streak"))
    if level >= 2:
        l_score = min(86.0, 34.0 + level * 1.15)
        candidates.append((l_score, f"「★ ʟᴠʟ {level}」", "level"))

    if not candidates:
        return {"tag": "", "source": "none", "locked": False}

    candidates.sort(key=lambda x: x[0], reverse=True)
    _, best_tag, best_src = candidates[0]
    return {"tag": best_tag[:16], "source": best_src, "locked": False}


async def push_tg_member_tag(bot: Bot, chat_id: int, user_id: int, tag: str) -> tuple[bool, str]:
    """Calls Telegram's setChatMemberTag API (supports both aiogram native method & raw HTTP fallback)."""
    clean = tag.strip()[:16]
    if hasattr(bot, "set_chat_member_tag"):
        try:
            await bot.set_chat_member_tag(chat_id=chat_id, user_id=user_id, tag=clean)
            return True, ""
        except Exception as e:
            return False, str(e)

    url = f"https://api.telegram.org/bot{bot.token}/setChatMemberTag"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                url,
                params={"chat_id": str(chat_id), "user_id": str(user_id), "tag": clean},
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                data = await resp.json()
                if data.get("ok"):
                    return True, ""
                return False, str(data.get("description") or "Telegram rejected tag")
    except Exception as e:
        return False, str(e)


async def sync_auto_tag(
    bot: Bot,
    db: SentinelDB,
    chat_id: int,
    user_id: int,
    *,
    force: bool = False,
) -> Optional[str]:
    """
    Updates a regular member's Telegram tag only when their winning Framed / Sleek badge
    actually changed (respects manual /settag protection + 5-min anti-flood throttle).
    """
    now = time.time()
    key = (chat_id, user_id)
    if not force and now - _SYNC_COOLDOWN.get(key, 0.0) < 300:
        return None
    _SYNC_COOLDOWN[key] = now

    rank_data = await db.get_user_rank(chat_id, user_id)
    if not rank_data or rank_data.get("tag_locked"):
        return None

    badge = compute_framed_sleek_badge(rank_data)
    new_tag = badge["tag"]
    if not new_tag or (not force and new_tag == (rank_data.get("last_applied_tag") or "")):
        return None

    try:
        cm = await bot.get_chat_member(chat_id, user_id)
        if cm.status in (
            ChatMemberStatus.CREATOR,
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.LEFT,
            ChatMemberStatus.KICKED,
        ):
            return None
    except Exception:
        return None

    ok, _ = await push_tg_member_tag(bot, chat_id, user_id, new_tag)
    if ok:
        await db.set_last_applied_tag(chat_id, user_id, new_tag)
        return new_tag
    return None
