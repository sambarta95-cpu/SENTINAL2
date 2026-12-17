import logging
from datetime import datetime, timedelta, timezone
from typing import List
from aiogram import Bot, F, Router
from aiogram.types import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select

from backend.ai.factory import get_ai_provider
from backend.config import settings
from backend.db.database import AsyncSessionLocal
from backend.db.models import (
    ApprovedAdmin,
    CustomPlugin,
    Escalation,
    Group,
    Member,
    MessageLog,
)
from backend.services.analytics import recalculate_group_health
from backend.services.moderation import (
    check_ban_evader,
    compute_risk_tier,
    needs_ai_evaluation,
    update_member_fingerprint,
)

logger = logging.getLogger(__name__)
router = Router(name="group_monitor")


async def _get_alert_recipients(db) -> List[int]:
    recipients = set()
    if settings.OWNER_ID:
        recipients.add(settings.OWNER_ID)
    res = await db.execute(
        select(ApprovedAdmin.telegram_id).where(ApprovedAdmin.notify_escalations == True)
    )
    for tid in res.scalars().all():
        recipients.add(tid)
    return list(recipients)


async def _dispatch_proof_alert(
    bot: Bot,
    recipients: List[int],
    escalation: Escalation,
    group_title: str,
    reason: str,
    warnings_count: int,
):
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🔨 Approve Ban", callback_data=f"esc:ban:{escalation.id}"),
                InlineKeyboardButton(text="🔇 Keep Muted", callback_data=f"esc:keep:{escalation.id}"),
            ],
            [
                InlineKeyboardButton(text="✅ Unmute & Dismiss", callback_data=f"esc:dismiss:{escalation.id}"),
            ],
        ]
    )

    alert_text = (
        f"🚨 <b>SENTINEL CRITICAL ESCALATION</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>Group:</b> {group_title}\n"
        f"<b>Member:</b> {escalation.full_name} (@{escalation.username or 'no_username'})\n"
        f"<b>User ID:</b> <code>{escalation.telegram_user_id}</code>\n"
        f"<b>Category:</b> <code>{escalation.violation_category.upper()}</code>\n"
        f"<b>Risk Score:</b> <b>{escalation.risk_score_at_event:.2f}</b> | Prior Warnings: {warnings_count}\n\n"
        f"<b>📌 Action Taken:</b> Member has been <b>MUTED immediately</b> pending your confirmation.\n\n"
        f"<b>🧾 Proof Message:</b>\n"
        f"<blockquote>{(escalation.proof_message or '')[:600]}</blockquote>\n\n"
        f"<b>🧠 AI Analysis:</b> {reason}"
    )

    for admin_id in recipients:
        try:
            await bot.send_message(chat_id=admin_id, text=alert_text, parse_mode="HTML", reply_markup=kb)
        except Exception as e:
            logger.warning("Could not DM alert to admin %s: %s", admin_id, e)


@router.message(F.chat.type.in_({"group", "supergroup"}))
async def monitor_group_message(message: Message, bot: Bot, burst_count: int = 1):
    if not message.from_user or message.from_user.is_bot:
        return

    text = message.text or message.caption or ""
    if not text.strip():
        return

    group_id = message.chat.id
    user = message.from_user
    now = datetime.now(timezone.utc)

    async with AsyncSessionLocal() as db:
        group = await db.get(Group, group_id)
        if not group:
            group = Group(
                id=group_id,
                title=message.chat.title or "Telegram Group",
                username=message.chat.username,
            )
            db.add(group)
            await db.flush()
        else:
            group.title = message.chat.title or group.title

        m_res = await db.execute(
            select(Member).where(Member.group_id == group_id, Member.telegram_id == user.id)
        )
        member = m_res.scalar_one_or_none()
        if not member:
            member = Member(
                telegram_id=user.id,
                group_id=group_id,
                username=user.username,
                full_name=user.full_name or "Unknown",
                risk_history_7d=[0.0],
                top_drivers=[],
            )
            db.add(member)
            await db.flush()
        else:
            member.username = user.username
            member.full_name = user.full_name or member.full_name

        member.total_messages += 1
        member.last_active_at = now
        update_member_fingerprint(member, text)

        # Check Keyword Trigger Custom Plugins
        kw_res = await db.execute(
            select(CustomPlugin).where(
                CustomPlugin.enabled == True,
                CustomPlugin.plugin_type == "keyword_reply",
                (CustomPlugin.group_id == group_id) | (CustomPlugin.group_id.is_(None)),
            )
        )
        lower_text = text.lower()
        for plugin in kw_res.scalars().all():
            cfg = plugin.config_json or {}
            keywords = [k.lower() for k in cfg.get("keywords", [])]
            if any(k in lower_text for k in keywords):
                reply_txt = cfg.get("reply_text")
                if reply_txt:
                    try:
                        await message.reply(reply_txt)
                    except Exception:
                        pass

        # Ban-Evader Check
        evader_match = await check_ban_evader(db, group_id, member)
        if evader_match:
            esc = Escalation(
                group_id=group_id,
                telegram_user_id=user.id,
                username=user.username,
                full_name=member.full_name,
                event_type="BAN_EVADER",
                title="Potential ban evader detected",
                description=f"{evader_match.similarity_score}% fingerprint similarity with @{evader_match.banned_username}",
                proof_message=text[:400],
                violation_category="ban_evasion",
                risk_score_at_event=max(member.risk_score, 0.65),
                status="PENDING",
            )
            db.add(esc)

        # Two-stage AI Moderation
        eval_result = {
            "is_violation": False,
            "category": "none",
            "severity": 0.0,
            "language": "other",
            "recommended_action": "none",
            "reason": "",
            "warning_message": "",
        }
        if burst_count >= 7:
            eval_result = {
                "is_violation": True,
                "category": "spam",
                "severity": 0.65,
                "language": "other",
                "recommended_action": "warn",
                "reason": f"High posting velocity ({burst_count} msgs / 10s)",
                "warning_message": f"⚠️ {user.full_name}, please slow down—flooding the chat is not allowed.",
            }
        elif needs_ai_evaluation(text, member, group.strictness_level):
            ai = get_ai_provider()
            eval_result = await ai.analyze_message(
                text=text,
                user_context={
                    "warnings_count": member.warnings_count,
                    "risk_score": member.risk_score,
                },
                strictness=group.strictness_level,
            )

        severity = float(eval_result.get("severity", 0.0))
        is_violation = bool(eval_result.get("is_violation", False))
        category = str(eval_result.get("category", "none"))
        action_taken = "none"

        if is_violation and severity >= 0.30:
            member.flagged_messages += 1
            delta = round(min(0.45, severity * 0.5), 2)
            member.risk_score = round(min(1.0, member.risk_score + delta), 2)

            hist = list(member.risk_history_7d or [])
            hist.append(member.risk_score)
            member.risk_history_7d = hist[-7:]

            drivers = list(member.top_drivers or [])
            drivers.insert(0, {"label": category.replace("_", " ").title(), "delta": f"+{delta:.2f}"})
            member.top_drivers = drivers[:3]

            should_mute = (
                severity >= settings.CRITICAL_MUTE_THRESHOLD
                or eval_result.get("recommended_action") == "mute_and_escalate"
                or member.warnings_count >= 3
            )

            if should_mute and group.auto_mute_enabled:
                action_taken = "muted"
                member.is_muted = True
                member.mutes_count += 1
                member.risk_score = max(member.risk_score, 0.78)
                member.risk_tier = compute_risk_tier(member.risk_score, member.is_banned)
                member.ai_review_summary = f"Muted for {category}: {eval_result.get('reason', '')}"

                try:
                    await message.delete()
                except Exception:
                    pass
                try:
                    await bot.restrict_chat_member(
                        chat_id=group_id,
                        user_id=user.id,
                        permissions=ChatPermissions(can_send_messages=False),
                        until_date=now + timedelta(days=7),
                    )
                except Exception as e:
                    logger.warning("Failed to mute user %s in group %s: %s", user.id, group_id, e)

                esc = Escalation(
                    group_id=group_id,
                    telegram_user_id=user.id,
                    username=user.username,
                    full_name=member.full_name,
                    event_type="CRITICAL_MUTE",
                    title=f"@{user.username or member.full_name} muted for {category}",
                    description=eval_result.get("reason", "Severe policy violation detected."),
                    proof_message=text[:800],
                    violation_category=category,
                    risk_score_at_event=member.risk_score,
                    status="PENDING",
                )
                db.add(esc)
                await db.flush()

                recipients = await _get_alert_recipients(db)
                await _dispatch_proof_alert(
                    bot=bot,
                    recipients=recipients,
                    escalation=esc,
                    group_title=group.title,
                    reason=eval_result.get("reason", ""),
                    warnings_count=member.warnings_count,
                )
            else:
                action_taken = "warned"
                member.warnings_count += 1
                member.risk_tier = compute_risk_tier(member.risk_score, member.is_banned)
                warn_msg = eval_result.get("warning_message") or (
                    f"⚠️ {user.full_name}, please maintain respectful language. "
                    f"(Warning {member.warnings_count}/3)"
                )
                try:
                    await message.reply(f"🛡️ <b>Sentinel Warning ({member.warnings_count}/3)</b>\n{warn_msg}", parse_mode="HTML")
                except Exception:
                    pass
        else:
            if member.risk_score > 0.0 and member.total_messages % 10 == 0:
                member.risk_score = round(max(0.0, member.risk_score - 0.02), 2)
                member.risk_tier = compute_risk_tier(member.risk_score, member.is_banned)

        log = MessageLog(
            group_id=group_id,
            telegram_user_id=user.id,
            telegram_message_id=message.message_id,
            text_snippet=text[:500],
            detected_language=str(eval_result.get("language", "other")),
            violation_category=category,
            severity=severity,
            action_taken=action_taken,
            ai_reason=eval_result.get("reason"),
        )
        db.add(log)

        if is_violation or member.total_messages % 25 == 0:
            await recalculate_group_health(db, group_id)

        await db.commit()
