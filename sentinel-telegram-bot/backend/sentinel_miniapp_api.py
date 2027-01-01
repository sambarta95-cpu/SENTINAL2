import asyncio
import hashlib
import hmac
import json
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import parse_qsl
from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.types import ChatPermissions
from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel
from sentinel_cards import CARD_TEMPLATES
from sentinel_db import SentinelDB
from sentinel_disable import (
    ADMIN_CMD_SET,
    ADMIN_DISABLEABLE,
    ALL_DISABLEABLE_SET,
    MEMBER_DISABLEABLE,
    SentinelDisableManager,
)
from sentinel_rose import LOCK_META, VALID_LOCK_TYPES
from sentinel_tags import compute_framed_sleek_badge, push_tg_member_tag, sync_auto_tag


def _parse_id_set(env_name: str) -> set[int]:
    raw = os.getenv(env_name, "")
    return {int(x.strip()) for x in raw.split(",") if x.strip().lstrip("-").isdigit()}


def validate_telegram_init_data(init_data: str, bot_token: str, max_age_sec: int = 86400) -> dict[str, Any]:
    """Verifies Telegram Mini App initData using official HMAC-SHA256 authentication."""
    if not init_data or not bot_token:
        raise HTTPException(status_code=401, detail="Open Sentinel from Telegram to authenticate.")
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", "")
    if not received_hash:
        raise HTTPException(status_code=401, detail="Missing Telegram signature.")

    check_str = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, check_str.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(calc_hash, received_hash):
        raise HTTPException(status_code=401, detail="Invalid Telegram signature.")

    auth_date = int(pairs.get("auth_date", "0") or 0)
    if auth_date and (time.time() - auth_date) > max_age_sec:
        raise HTTPException(status_code=401, detail="Session expired. Reopen from Telegram.")

    try:
        user_obj = json.loads(pairs.get("user", "{}"))
    except Exception:
        user_obj = {}
    if not user_obj.get("id"):
        raise HTTPException(status_code=401, detail="Missing Telegram user.")
    return {"user": user_obj, "raw": pairs}


class CardPrefsReq(BaseModel):
    template: Optional[str] = None
    avatar_shape: Optional[str] = None
    tagline: Optional[str] = None


class LockReq(BaseModel):
    chat_id: int
    lock_type: Optional[str] = None
    locked: Optional[bool] = None
    clear_all: bool = False


class CmdToggleReq(BaseModel):
    chat_id: int
    cmd_name: str
    disabled: bool


class SettingsReq(BaseModel):
    chat_id: int
    updates: dict[str, Any]


class ReactionReq(BaseModel):
    chat_id: int
    action: str  # "upsert" | "delete"
    trigger_word: str
    react_emoji: Optional[str] = None
    reply_text: Optional[str] = None
    react_big: Optional[bool] = None


class BlacklistReq(BaseModel):
    chat_id: int
    action: str  # "add" | "remove" | "mode"
    word: Optional[str] = None
    mode: Optional[str] = None


class QuoteDelReq(BaseModel):
    chat_id: int
    quote_id: int


class MemberActionReq(BaseModel):
    chat_id: int
    user_id: int
    display_name: str = "Member"
    action: str  # "mute" | "warn" | "approve" | "ban" | "settag" | "untag"
    reason: str = ""
    tag: str = ""


class AdminRightsReq(BaseModel):
    chat_id: int
    user_id: int
    display_name: str = "Member"
    sentinel_admin: Optional[bool] = None
    rights: Optional[dict[str, bool]] = None
    demote: bool = False


class SyncTagsReq(BaseModel):
    chat_id: int


class ImportHistoryReq(BaseModel):
    chat_id: int
    members: list[dict[str, Any]]
    busiest_day: Optional[dict[str, Any]] = None
    duos: Optional[list[dict[str, Any]]] = None


def create_miniapp_router(
    db: SentinelDB,
    bot: Bot,
    disable_mgr: SentinelDisableManager,
    bot_token: Optional[str] = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/miniapp", tags=["miniapp"])
    token = bot_token or os.getenv("BOT_TOKEN", "") or bot.token
    owner_ids = _parse_id_set("OWNER_ID") | _parse_id_set("AUTHORIZED_IDS")

    async def _auth(x_telegram_init_data: str) -> dict[str, Any]:
        return validate_telegram_init_data(x_telegram_init_data, token)["user"]

    async def _get_role(chat_id: int, user_id: int) -> str:
        if user_id in owner_ids:
            return "owner"
        try:
            cm = await bot.get_chat_member(chat_id, user_id)
            if cm.status == ChatMemberStatus.CREATOR:
                return "owner"
            if cm.status == ChatMemberStatus.ADMINISTRATOR:
                return "admin"
        except Exception:
            pass
        if await db.is_rose_admin(chat_id, user_id):
            return "admin"
        return "member"

    async def _require_admin(chat_id: int, x_telegram_init_data: str) -> tuple[dict[str, Any], str]:
        user = await _auth(x_telegram_init_data)
        role = await _get_role(chat_id, int(user["id"]))
        if role not in ("owner", "admin"):
            raise HTTPException(status_code=403, detail="Admin access required.")
        return user, role

    @router.get("/bootstrap")
    async def bootstrap(
        chat_id: Optional[int] = Query(default=None),
        x_telegram_init_data: str = Header(default=""),
    ):
        user = await _auth(x_telegram_init_data)
        uid = int(user["id"])
        chats = await db.list_known_chats()
        active_chat_id = chat_id or (chats[0]["chat_id"] if chats else None)

        templates_meta = [
            {
                "id": k,
                "label": v["label"],
                "accent": v["accent_hex"],
                "accent2": v["accent2_hex"],
                "glow": v["glow_rgba"],
                "bg_top": f"rgb{v['bg_top']}",
                "bg_bot": f"rgb{v['bg_bot']}",
            }
            for k, v in CARD_TEMPLATES.items()
        ]

        if active_chat_id is None:
            return {
                "user": user,
                "role": "owner" if uid in owner_ids else "member",
                "chats": [],
                "active_chat_id": None,
                "templates": templates_meta,
            }

        role = await _get_role(active_chat_id, uid)
        prefs = await db.get_card_prefs(uid)
        rank_data = await db.get_user_rank(active_chat_id, uid)
        badge = compute_framed_sleek_badge(rank_data)
        insights = await db.get_member_insights(active_chat_id, uid)
        chronicle = await db.get_chronicle(active_chat_id)

        payload: dict[str, Any] = {
            "user": user,
            "role": role,
            "chats": chats,
            "active_chat_id": active_chat_id,
            "card_prefs": prefs,
            "templates": templates_meta,
            "profile": rank_data or {
                "user_id": uid,
                "name": user.get("first_name", "Member"),
                "username": user.get("username", ""),
                "total_messages": 0,
                "global_messages": 0,
                "rep": 0,
                "level": 1,
                "current_xp": 0,
                "needed_xp": 100,
                "percent": 0,
                "rank": 0,
                "total_members": 0,
                "current_streak": 0,
                "longest_streak": 0,
            },
            "badge": badge,
            "insights": insights,
            "chronicle": chronicle,
        }

        if role in ("owner", "admin"):
            payload["admin"] = {
                "pulse": await db.get_group_pulse(active_chat_id),
                "locks": sorted(await db.get_locks(active_chat_id)),
                "lock_catalog": [{"id": k, "icon": ic, "label": lb} for k, ic, lb in LOCK_META],
                "disabled_cmds": sorted(await disable_mgr.get_disabled(active_chat_id)),
                "member_cmds": [{"id": k, "label": lb} for k, lb in MEMBER_DISABLEABLE],
                "admin_cmds": [{"id": k, "label": lb} for k, lb in ADMIN_DISABLEABLE],
                "settings": await db.get_chat_settings(active_chat_id),
                "reactions": await db.list_filters(active_chat_id),
                "blacklist": await db.list_blacklist_words(active_chat_id),
                "today": await db.get_today_analytics(active_chat_id),
            }

        return payload

    @router.get("/leaderboard")
    async def get_leaderboard(
        chat_id: int = Query(...),
        period: str = Query(default="all"),
        x_telegram_init_data: str = Header(default=""),
    ):
        await _auth(x_telegram_init_data)
        if period not in ("all", "daily", "weekly", "monthly", "rep", "streaks"):
            period = "all"
        rows = await db.get_leaderboard(chat_id, period=period, limit=25)
        return {"period": period, "rows": rows}

    @router.post("/card-prefs")
    async def save_card_prefs(req: CardPrefsReq, x_telegram_init_data: str = Header(default="")):
        user = await _auth(x_telegram_init_data)
        uid = int(user["id"])
        tpl = req.template if (req.template in CARD_TEMPLATES) else None
        shape = req.avatar_shape if (req.avatar_shape in ("circle", "rounded")) else None
        tag = req.tagline[:38] if req.tagline is not None else None
        saved = await db.set_card_prefs(uid, template=tpl, avatar_shape=shape, tagline=tag)
        return {"ok": True, "card_prefs": saved}

    @router.post("/admin/locks")
    async def admin_locks(req: LockReq, x_telegram_init_data: str = Header(default="")):
        user, _ = await _require_admin(req.chat_id, x_telegram_init_data)
        if req.clear_all:
            await db.clear_locks(req.chat_id)
            return {"ok": True, "locks": []}
        if not req.lock_type or req.lock_type not in VALID_LOCK_TYPES:
            raise HTTPException(status_code=400, detail="Invalid lock type.")
        locks = await db.set_lock(req.chat_id, req.lock_type, bool(req.locked), updated_by=int(user["id"]))
        return {"ok": True, "locks": sorted(locks)}

    @router.post("/admin/commands")
    async def admin_commands(req: CmdToggleReq, x_telegram_init_data: str = Header(default="")):
        user, role = await _require_admin(req.chat_id, x_telegram_init_data)
        cmd = req.cmd_name.lower().strip()
        if cmd not in ALL_DISABLEABLE_SET:
            raise HTTPException(status_code=400, detail="Command is not disableable.")
        if cmd in ADMIN_CMD_SET and role != "owner":
            raise HTTPException(status_code=403, detail="Only the group owner can toggle admin processes.")
        res = await db.set_cmd_disabled(req.chat_id, cmd, req.disabled, by_uid=int(user["id"]))
        disable_mgr.invalidate(req.chat_id)
        return {"ok": True, "disabled_cmds": sorted(res)}

    @router.post("/admin/settings")
    async def admin_settings(req: SettingsReq, x_telegram_init_data: str = Header(default="")):
        _, role = await _require_admin(req.chat_id, x_telegram_init_data)
        allowed = {
            "welcome_enabled", "welcome_text", "clean_welcome",
            "goodbye_enabled", "goodbye_text", "clean_service",
            "reports_enabled", "warn_limit", "blacklist_mode",
        }
        if role == "owner":
            allowed.add("ai_mod_enabled")
        filtered = {k: v for k, v in req.updates.items() if k in allowed}
        if "warn_limit" in filtered:
            filtered["warn_limit"] = max(1, min(10, int(filtered["warn_limit"])))
        saved = await db.update_chat_settings(req.chat_id, **filtered)
        return {"ok": True, "settings": saved}

    @router.post("/admin/reactions")
    async def admin_reactions(req: ReactionReq, x_telegram_init_data: str = Header(default="")):
        user, _ = await _require_admin(req.chat_id, x_telegram_init_data)
        trig = req.trigger_word.strip().lower()[:32]
        if not trig:
            raise HTTPException(status_code=400, detail="Trigger word required.")
        if req.action == "delete":
            await db.remove_filter(req.chat_id, trig)
        else:
            await db.upsert_filter(
                req.chat_id,
                trig,
                react_emoji=req.react_emoji if req.react_emoji is not None else None,
                reply_text=req.reply_text if req.reply_text is not None else None,
                react_big=req.react_big,
                added_by=int(user["id"]),
            )
        return {"ok": True, "reactions": await db.list_filters(req.chat_id)}

    @router.post("/admin/blacklist")
    async def admin_blacklist(req: BlacklistReq, x_telegram_init_data: str = Header(default="")):
        user, _ = await _require_admin(req.chat_id, x_telegram_init_data)
        if req.action == "add" and req.word:
            for w in req.word.split(","):
                if w.strip():
                    await db.add_blacklist_word(req.chat_id, w.strip().lower(), int(user["id"]))
        elif req.action == "remove" and req.word:
            await db.remove_blacklist_word(req.chat_id, req.word.strip().lower())
        elif req.action == "mode" and req.mode in ("delete", "warn", "mute", "ban"):
            await db.update_chat_settings(req.chat_id, blacklist_mode=req.mode)
        return {
            "ok": True,
            "blacklist": await db.list_blacklist_words(req.chat_id),
            "settings": await db.get_chat_settings(req.chat_id),
        }

    @router.post("/admin/quotes/delete")
    async def admin_delete_quote(req: QuoteDelReq, x_telegram_init_data: str = Header(default="")):
        await _require_admin(req.chat_id, x_telegram_init_data)
        await db.delete_quote(req.chat_id, req.quote_id)
        return {"ok": True, "quotes": await db.list_quotes(req.chat_id)}

    @router.post("/admin/member-action")
    async def admin_member_action(req: MemberActionReq, x_telegram_init_data: str = Header(default="")):
        user, _ = await _require_admin(req.chat_id, x_telegram_init_data)
        admin_uid = int(user["id"])
        act = req.action.lower()

        if act == "mute":
            await bot.restrict_chat_member(
                req.chat_id, req.user_id,
                permissions=ChatPermissions(can_send_messages=False),
                until_date=datetime.now(timezone.utc) + timedelta(hours=1),
            )
            return {"ok": True, "message": f"Muted {req.display_name} for 1h."}

        if act == "warn":
            cnt = await db.add_manual_warn(req.chat_id, req.user_id, req.reason or "Mini App warn")
            return {"ok": True, "message": f"Warned {req.display_name} (total: {cnt})."}

        if act == "approve":
            await db.approve_user(req.chat_id, req.user_id, req.display_name, admin_uid)
            return {"ok": True, "message": f"Approved {req.display_name}."}

        if act == "ban":
            await bot.ban_chat_member(req.chat_id, req.user_id)
            return {"ok": True, "message": f"Banned {req.display_name}."}

        if act in ("settag", "untag"):
            clean_tag = "" if act == "untag" else req.tag.strip()[:16]
            ok, err = await push_tg_member_tag(bot, req.chat_id, req.user_id, clean_tag)
            if not ok:
                raise HTTPException(status_code=400, detail=err)
            await db.set_member_tag_state(req.chat_id, req.user_id, req.display_name, clean_tag, locked=bool(clean_tag))
            if act == "untag":
                await sync_auto_tag(bot, db, req.chat_id, req.user_id, force=True)
            return {
                "ok": True,
                "message": f"Pinned manual tag '{clean_tag}'." if clean_tag else "Unlocked — auto-tag active.",
            }

        raise HTTPException(status_code=400, detail="Unsupported action.")

    @router.get("/admin/member-rights")
    async def get_member_rights(
        chat_id: int = Query(...),
        user_id: int = Query(...),
        x_telegram_init_data: str = Header(default=""),
    ):
        _, role = await _require_admin(chat_id, x_telegram_init_data)
        if role != "owner":
            raise HTTPException(status_code=403, detail="Owner only.")

        is_sentinel_admin = await db.is_rose_admin(chat_id, user_id)
        tg_status = "member"
        rights = {
            "can_delete_messages": False,
            "can_restrict_members": False,
            "can_pin_messages": False,
            "can_invite_users": False,
            "can_manage_video_chats": False,
            "can_manage_tags": False,
        }
        try:
            cm = await bot.get_chat_member(chat_id, user_id)
            tg_status = str(cm.status.value if hasattr(cm.status, "value") else cm.status)
            if cm.status == ChatMemberStatus.ADMINISTRATOR:
                for k in rights:
                    rights[k] = bool(getattr(cm, k, False))
        except Exception:
            pass

        return {
            "user_id": user_id,
            "tg_status": tg_status,
            "sentinel_admin": is_sentinel_admin,
            "rights": rights,
        }

    @router.post("/admin/member-rights")
    async def update_member_rights(req: AdminRightsReq, x_telegram_init_data: str = Header(default="")):
        user, role = await _require_admin(req.chat_id, x_telegram_init_data)
        if role != "owner":
            raise HTTPException(status_code=403, detail="Only the group owner can edit admin rights.")

        if req.sentinel_admin is not None:
            if req.sentinel_admin:
                await db.grant_rose_admin(req.chat_id, req.user_id, req.display_name, int(user["id"]))
            else:
                await db.revoke_rose_admin(req.chat_id, req.user_id)

        if req.demote:
            try:
                await bot.promote_chat_member(
                    chat_id=req.chat_id,
                    user_id=req.user_id,
                    can_manage_chat=False,
                    can_delete_messages=False,
                    can_restrict_members=False,
                    can_pin_messages=False,
                    can_invite_users=False,
                    can_manage_video_chats=False,
                    can_promote_members=False,
                    can_change_info=False,
                )
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Demote failed: {e}")
            return {"ok": True, "message": f"Demoted {req.display_name}."}

        if req.rights is not None:
            allowed_keys = {
                "can_delete_messages",
                "can_restrict_members",
                "can_pin_messages",
                "can_invite_users",
                "can_manage_video_chats",
                "can_manage_tags",
            }
            payload = {k: bool(v) for k, v in req.rights.items() if k in allowed_keys}
            try:
                try:
                    await bot.promote_chat_member(chat_id=req.chat_id, user_id=req.user_id, **payload)
                except TypeError:
                    payload.pop("can_manage_tags", None)
                    await bot.promote_chat_member(chat_id=req.chat_id, user_id=req.user_id, **payload)
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Telegram rejected rights update: {e}")

        return {"ok": True, "message": f"Updated rights for {req.display_name}."}

    @router.post("/admin/sync-tags")
    async def admin_sync_tags(req: SyncTagsReq, x_telegram_init_data: str = Header(default="")):
        await _require_admin(req.chat_id, x_telegram_init_data)
        top_lb = await db.get_leaderboard(req.chat_id, period="all", limit=25)
        top_st = await db.get_leaderboard(req.chat_id, period="streaks", limit=15)
        uids = list({r["user_id"] for r in top_lb + top_st})
        updated = 0
        for uid in uids[:30]:
            res = await sync_auto_tag(bot, db, req.chat_id, uid, force=True)
            if res:
                updated += 1
            await asyncio.sleep(0.15)
        return {"ok": True, "updated": updated, "checked": len(uids[:30])}

    @router.post("/admin/import-history")
    async def admin_import_history(req: ImportHistoryReq, x_telegram_init_data: str = Header(default="")):
        await _require_admin(req.chat_id, x_telegram_init_data)
        if not req.members:
            raise HTTPException(status_code=400, detail="No members found in export.")
        imported = await db.bulk_import_members(
            req.chat_id,
            req.members[:5000],
            busiest_day=req.busiest_day,
            duos=req.duos,
        )
        return {"ok": True, "imported": imported}

    return router
