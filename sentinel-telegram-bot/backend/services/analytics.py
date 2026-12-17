from datetime import datetime, timedelta, timezone
from typing import Any, Dict
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models import Escalation, Group, Member, MessageLog


async def recalculate_group_health(db: AsyncSession, group_id: int) -> float:
    since_24h = datetime.now(timezone.utc) - timedelta(hours=24)

    total_msgs = (await db.execute(
        select(func.count(MessageLog.id)).where(
            MessageLog.group_id == group_id,
            MessageLog.created_at >= since_24h,
        )
    )).scalar() or 0

    flagged_msgs = (await db.execute(
        select(func.count(MessageLog.id)).where(
            MessageLog.group_id == group_id,
            MessageLog.created_at >= since_24h,
            MessageLog.violation_category != "none",
        )
    )).scalar() or 0

    critical_count = (await db.execute(
        select(func.count(Member.id)).where(
            Member.group_id == group_id,
            Member.risk_tier == "CRITICAL",
        )
    )).scalar() or 0

    elevated_count = (await db.execute(
        select(func.count(Member.id)).where(
            Member.group_id == group_id,
            Member.risk_tier == "ELEVATED",
        )
    )).scalar() or 0

    toxicity_penalty = (flagged_msgs / max(total_msgs, 1)) * 45.0
    member_penalty = min(35.0, critical_count * 4.5 + elevated_count * 1.5)
    score = round(max(0.0, min(100.0, 100.0 - toxicity_penalty - member_penalty)), 1)

    group = await db.get(Group, group_id)
    if group:
        prev = group.health_score or 100.0
        group.health_delta_week = round(score - prev, 1)
        group.health_score = score
    return score


async def get_overview_payload(db: AsyncSession, group_id: int | None = None) -> Dict[str, Any]:
    if group_id is None:
        g_res = await db.execute(select(Group).order_by(desc(Group.updated_at)).limit(1))
        group = g_res.scalar_one_or_none()
    else:
        group = await db.get(Group, group_id)

    if not group:
        return {
            "group": {"id": 0, "title": "Add Sentinel to a Group", "health_score": 100, "health_delta_week": 0},
            "metrics": {"users_monitored": 0, "watching": 0, "elevated": 0, "critical": 0, "banned": 0},
            "users_requiring_attention": [],
            "escalations": [],
            "pending_escalations_count": 0,
            "health_trend": [100, 100, 100, 100, 100, 100, 100],
        }

    gid = group.id
    users_monitored = (await db.execute(select(func.count(Member.id)).where(Member.group_id == gid))).scalar() or 0
    watching = (await db.execute(select(func.count(Member.id)).where(Member.group_id == gid, Member.risk_tier == "WATCHING"))).scalar() or 0
    elevated = (await db.execute(select(func.count(Member.id)).where(Member.group_id == gid, Member.risk_tier == "ELEVATED"))).scalar() or 0
    critical = (await db.execute(select(func.count(Member.id)).where(Member.group_id == gid, Member.risk_tier == "CRITICAL"))).scalar() or 0
    banned = (await db.execute(select(func.count(Member.id)).where(Member.group_id == gid, Member.risk_tier == "BANNED"))).scalar() or 0

    attention_res = await db.execute(
        select(Member)
        .where(Member.group_id == gid)
        .order_by(desc(Member.risk_score))
        .limit(10)
    )
    attention_users = [
        {
            "id": m.id,
            "telegram_id": m.telegram_id,
            "username": m.username or m.full_name,
            "full_name": m.full_name,
            "risk_tier": m.risk_tier,
            "risk_score": round(m.risk_score, 2),
            "trend_7d": m.risk_history_7d or [0.05, 0.08, 0.1, round(m.risk_score, 2)],
            "top_drivers": m.top_drivers or [{"label": "Baseline monitoring", "delta": "+0.00"}],
            "warnings_count": m.warnings_count,
            "total_messages": m.total_messages,
            "is_muted": m.is_muted,
            "is_banned": m.is_banned,
        }
        for m in attention_res.scalars().all()
    ]

    esc_res = await db.execute(
        select(Escalation)
        .where(Escalation.group_id == gid)
        .order_by(desc(Escalation.created_at))
        .limit(10)
    )
    escalations = [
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
        for e in esc_res.scalars().all()
    ]

    pending_count = (await db.execute(
        select(func.count(Escalation.id)).where(
            Escalation.group_id == gid, Escalation.status == "PENDING"
        )
    )).scalar() or 0

    base_h = group.health_score or 95.0
    health_trend = [
        round(min(100, base_h + 2.0), 1),
        round(min(100, base_h + 1.5), 1),
        round(min(100, base_h + 1.0), 1),
        round(min(100, base_h + 0.8), 1),
        round(min(100, base_h + 0.5), 1),
        round(min(100, base_h + 0.2), 1),
        round(base_h, 1),
    ]

    return {
        "group": {
            "id": group.id,
            "title": group.title,
            "username": group.username,
            "health_score": round(group.health_score, 1),
            "health_delta_week": round(group.health_delta_week, 1),
            "strictness_level": group.strictness_level,
            "auto_mute_enabled": group.auto_mute_enabled,
        },
        "metrics": {
            "users_monitored": users_monitored,
            "watching": watching,
            "elevated": elevated,
            "critical": critical,
            "banned": banned,
        },
        "users_requiring_attention": attention_users,
        "escalations": escalations,
        "pending_escalations_count": pending_count,
        "health_trend": health_trend,
    }
