from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.auth import require_authorized_admin
from backend.config import settings
from backend.db.database import get_db
from backend.db.models import (
    ApprovedAdmin,
    BanEvaderMatch,
    CustomPlugin,
    Escalation,
    Group,
    Member,
    MessageLog,
)
from backend.services.analytics import get_overview_payload

router = APIRouter(prefix="/api")


@router.get("/health")
async def healthcheck():
    return {
        "status": "operational",
        "ai_provider": settings.AI_PROVIDER,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/overview")
async def api_overview(
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_authorized_admin),
):
    return await get_overview_payload(db)


@router.get("/users")
async def api_users(
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=100),
    search: str = Query(""),
    tier: str = Query("ALL"),
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_authorized_admin),
):
    q = select(Member)
    if search:
        pattern = f"%{search}%"
        q = q.where((Member.username.ilike(pattern)) | (Member.full_name.ilike(pattern)))
    if tier != "ALL":
        q = q.where(Member.risk_tier == tier)

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    rows = (await db.execute(
        q.order_by(desc(Member.risk_score)).offset((page - 1) * limit).limit(limit)
    )).scalars().all()

    return {
        "total": total,
        "page": page,
        "limit": limit,
        "items": [
            {
                "id": m.id,
                "telegram_id": m.telegram_id,
                "username": m.username or m.full_name,
                "full_name": m.full_name,
                "risk_tier": m.risk_tier,
                "risk_score": round(m.risk_score, 2),
                "trend_7d": m.risk_history_7d or [0.0, round(m.risk_score, 2)],
                "top_drivers": m.top_drivers or [],
                "warnings_count": m.warnings_count,
                "total_messages": m.total_messages,
                "flagged_messages": m.flagged_messages,
                "is_muted": m.is_muted,
                "is_banned": m.is_banned,
                "ai_review_summary": m.ai_review_summary,
                "last_active_at": m.last_active_at.isoformat() if m.last_active_at else "",
            }
            for m in rows
        ],
    }


@router.get("/escalations")
async def api_escalations(
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_authorized_admin),
):
    rows = (await db.execute(select(Escalation).order_by(desc(Escalation.created_at)).limit(50))).scalars().all()
    return [
        {
            "id": e.id,
            "telegram_user_id": e.telegram_user_id,
            "username": e.username or e.full_name,
            "event_type": e.event_type,
            "title": e.title,
            "description": e.description,
            "proof_message": e.proof_message,
            "violation_category": e.violation_category,
            "risk_score": round(e.risk_score_at_event, 2),
            "status": e.status,
            "created_at": e.created_at.isoformat() if e.created_at else "",
        }
        for e in rows
    ]


class EscalationActionReq(BaseModel):
    action: str  # "ban" | "keep" | "dismiss"


@router.post("/escalations/{esc_id}/action")
async def api_escalation_action(
    esc_id: int,
    body: EscalationActionReq,
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_authorized_admin),
):
    esc = await db.get(Escalation, esc_id)
    if not esc:
        raise HTTPException(status_code=404, detail="Escalation not found")

    if body.action == "ban":
        esc.status = "APPROVED_BAN"
    elif body.action == "keep":
        esc.status = "KEPT_MUTED"
    elif body.action == "dismiss":
        esc.status = "DISMISSED"
    else:
        raise HTTPException(status_code=400, detail="Invalid action")

    esc.resolved_by = admin["id"]
    esc.resolved_at = datetime.now(timezone.utc)
    await db.commit()
    return {"ok": True, "status": esc.status}


@router.get("/ban-evaders")
async def api_ban_evaders(
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_authorized_admin),
):
    rows = (await db.execute(select(BanEvaderMatch).order_by(desc(BanEvaderMatch.created_at)).limit(40))).scalars().all()
    return [
        {
            "id": b.id,
            "suspect_user_id": b.suspect_user_id,
            "suspect_username": b.suspect_username,
            "banned_user_id": b.banned_user_id,
            "banned_username": b.banned_username,
            "similarity_score": b.similarity_score,
            "match_signals": b.match_signals or [],
            "status": b.status,
            "created_at": b.created_at.isoformat() if b.created_at else "",
        }
        for b in rows
    ]


@router.get("/community")
async def api_community(
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_authorized_admin),
):
    lang_rows = (await db.execute(
        select(MessageLog.detected_language, func.count(MessageLog.id))
        .group_by(MessageLog.detected_language)
    )).all()
    plugins = (await db.execute(select(CustomPlugin).order_by(desc(CustomPlugin.created_at)))).scalars().all()
    return {
        "languages": {lang: cnt for lang, cnt in lang_rows},
        "plugins": [
            {
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "plugin_type": p.plugin_type,
                "enabled": p.enabled,
            }
            for p in plugins
        ],
    }


class AddAdminReq(BaseModel):
    telegram_id: int
    full_name: str = ""


@router.get("/settings")
async def api_get_settings(
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_authorized_admin),
):
    g_res = await db.execute(select(Group).order_by(desc(Group.updated_at)).limit(1))
    group = g_res.scalar_one_or_none()
    admins = (await db.execute(select(ApprovedAdmin))).scalars().all()
    return {
        "ai_provider": settings.AI_PROVIDER,
        "ai_model": settings.GEMINI_MODEL if settings.AI_PROVIDER == "gemini" else settings.CLAUDE_MODEL,
        "strictness_level": group.strictness_level if group else "balanced",
        "auto_mute_enabled": group.auto_mute_enabled if group else True,
        "approved_admins": [
            {"id": a.id, "telegram_id": a.telegram_id, "full_name": a.full_name or a.username or f"ID {a.telegram_id}"}
            for a in admins
        ],
    }


@router.post("/settings/admins")
async def api_add_admin(
    body: AddAdminReq,
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_authorized_admin),
):
    if admin["role"] != "owner":
        raise HTTPException(status_code=403, detail="Only the Owner can add approved admins.")
    existing = await db.execute(select(ApprovedAdmin).where(ApprovedAdmin.telegram_id == body.telegram_id))
    if not existing.scalar_one_or_none():
        db.add(ApprovedAdmin(telegram_id=body.telegram_id, full_name=body.full_name, approved_by=admin["id"]))
        await db.commit()
    return {"ok": True}


class UpdateGroupSettingsReq(BaseModel):
    strictness_level: str = "balanced"
    auto_mute_enabled: bool = True


@router.post("/settings/group")
async def api_update_group_settings(
    body: UpdateGroupSettingsReq,
    db: AsyncSession = Depends(get_db),
    admin=Depends(require_authorized_admin),
):
    g_res = await db.execute(select(Group).order_by(desc(Group.updated_at)).limit(1))
    group = g_res.scalar_one_or_none()
    if group:
        group.strictness_level = body.strictness_level
        group.auto_mute_enabled = body.auto_mute_enabled
        await db.commit()
    return {"ok": True}
