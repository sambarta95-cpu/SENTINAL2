import logging
import re
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Tuple

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.types import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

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

# Strict anti-flood tracker: 5+ messages within 5.0 seconds
FLOOD_MAX_MSGS = 5
FLOOD_WINDOW_SECONDS = 5.0
FLOOD_ALERT_COOLDOWN = 6.0

_flood_windows: Dict[Tuple[int, int], deque] = defaultdict(deque)
_flood_cooldowns: Dict[Tuple[int, int], float] = {}
_admin_cache: Dict[Tuple[int, int], Tuple[float, bool]] = {}


def _record_and_check_flood(group_id: int, user_id: int) -> int:
    """Returns message count in the last 5.0s if flooding (>=5), else 0."""
    now_mono = time.monotonic()
    key = (group_id, user_id)
    dq = _flood_windows[key]
    while dq and (now_mono - dq[0]) > FLOOD_WINDOW_SECONDS:
        dq.popleft()
    dq.append(now_mono)

    if len(dq) >= FLOOD_MAX_MSGS:
        last_alert = _flood_cooldowns.get(key, 0.0)
        count = len(dq)
        dq.clear()
        if (now_mono - last_alert) >= FLOOD_ALERT_COOLDOWN:
            _flood_cooldowns[key] = now_mono
            return count
    return 0


async def _is_exempt_user(db, bot: Bot, group_id: int, user_id: int) -> bool:
    """Exempts Owner, ApprovedAdmins, group admins/creators, and /approve whitelisted users."""
    if settings.OWNER_ID and user_id == settings.OWNER_ID:
        return True

    # Check Sentinel ApprovedAdmin table
    adm = await db.execute(
        select(ApprovedAdmin.telegram_id).where(ApprovedAdmin.telegram_id == user_id)
    )
    if adm.scalar_one_or_none() is not None:
        return True

    # Check /approve whitelist table
    try:
        appr = await db.execute(
            text("SELECT 1 FROM sentinel_approved WHERE chat_id = :cid AND user_id = :uid LIMIT 1"),
            {"cid": group_id, "uid": user_id},
        )
        if appr.first() is not None:
            return True
    except Exception:
        pass

    # Check Telegram group admin / creator status (cached 60s)
    now_mono = time.monotonic()
    cache_key = (group_id, user_id)
    cached = _admin_cache.get(cache_key)
    if cached and (now_mono - cached[0]) < 60.0:
        return cached[1]

    is_tg_admin = False
    try:
        cm = await bot.get_chat_member(group_id, user_id)
        is_tg_admin = cm.status in (ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR)
    except Exception:
        is_tg_admin = False

    _admin_cache[cache_key] = (now_mono, is_tg_admin)
    return is_tg_admin


async def _get_or_create_group(db, group_id: int, title: str, username: str | None) -> Group:
    group = await db.get(Group, group_id)
    if group:
        group.title = title or group.title
        return group
    try:
        async with db.begin_nested():
            group = Group(id=group_id, title=title or "Telegram Group", username=username)
            db.add(group)
            await db.flush()
            return group
    except IntegrityError:
        return await db.get(Group, group_id)


async def _get_or_create_member(db, group_id: int, user) -> Member:
    m_res = await db.execute(
        select(Member).where(Member.group_id == group_id, Member.telegram_id == user.id)
    )
    member = m_res.scalar_one_or_none()
    if member:
        member.username = user.username
        member.full_name = user.full_name or member.full_name
        return member

    try:
        async with db.begin_nested():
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
            return member
    except IntegrityError:
        m_res = await db.execute(
            select(Member).where(Member.group_id == group_id, Member.telegram_id == user.id)
        )
        return m_res.scalar_one()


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


def _should_skip_ai_for_short_benign(msg_text: str, member: Member) -> bool:
    """Avoid wasting Gemini API quota on 1-3 char harmless messages like 'hi', 'ok', 'lol'."""
    if member.warnings_count > 0 or member.risk_score >= 0.30:
        return False
    cleaned = re.sub(r"[^a-zA-Z0-9\u0900-\u097F]", "", msg_text)
    return len(cleaned) < 4


@router.message(F.chat.type.in_({"group", "supergroup"}))
async def monitor_group_message(message: Message, bot: Bot, burst_count: int = 1):
    if message.sender_chat or not message.from_user or message.from_user.is_bot:
        return

    msg_text = (message.text or message.caption or "").strip()
    lower_text = msg_text.lower()

    # Never moderate bot commands
    if msg_text.startswith("/") or lower_text in {"rep list", "replist"}:
        return

    group_id = message.chat.id
    user = message.from_user
    now = datetime.now(timezone.utc)

    async with AsyncSessionLocal() as db:
        group = await _get_or_create_group(db, group_id, message.chat.title or "Telegram Group", message.chat.username)
        member = await _get_or_create_member(db, group_id, user)

        member.total_messages += 1
        member.last_active_at = now
        if msg_text:
            update_member_fingerprint(member, msg_text)

        # Check Keyword Trigger Custom Plugins
        if msg_text:
            kw_res = await db.execute(
                select(CustomPlugin).where(
                    CustomPlugin.enabled == True,
                    CustomPlugin.plugin_type == "keyword_reply",
                    (CustomPlugin.group_id == group_id) | (CustomPlugin.group_id.is_(None)),
                )
            )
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

        # Exempt admins, owner, ApprovedAdmins, and /approve users from all moderation & AI calls
        if await _is_exempt_user(db, bot, group_id, user.id):
            await db.commit()
            return

        # Strict 5+ back-to-back messages in <= 5 seconds anti-flood check (covers stickers/media too)
        flood_hits = _record_and_check_flood(group_id, user.id)

        if not msg_text and flood_hits == 0:
            await db.commit()
            return

        # Ban-Evader Check
        if msg_text:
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
                    proof_message=msg_text[:400],
                    violation_category="ban_evasion",
                    risk_score_at_event=max(member.risk_score, 0.65),
                    status="PENDING",
                )
                db.add(esc)

        # Two-stage Moderation (Local Anti-Flood -> Selective AI Evaluation)
        eval_result = {
            "is_violation": False,
            "category": "none",
            "severity": 0.0,
            "language": "other",
            "recommended_action": "none",
            "reason": "",
            "warning_message": "",
        }

        if flood_hits >= FLOOD_MAX_MSGS:
            eval_result = {
                "is_violation": True,
                "category": "spam",
                "severity": 0.65,
                "language": "other",
                "recommended_action": "warn",
                "reason": f"Flooding ({flood_hits} back-to-back messages within {int(FLOOD_WINDOW_SECONDS)}s)",
                "warning_message": f"⚠️ {user.full_name}, slow down—sending 5+ messages in 5 seconds (flooding) is not allowed.",
            }
        elif msg_text and not _should_skip_ai_for_short_benign(msg_text, member) and needs_ai_evaluation(msg_text, member, group.strictness_level):
            ai = get_ai_provider()
            eval_result = await ai.analyze_message(
                text=msg_text,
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
                    proof_message=(msg_text or "[media flood]")[:800],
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

            # Sync warning / hate speech flags into Sentinel stats tables for the Mini App
            try:
                is_hate = category == "hate_speech"
                await db.execute(
                    text("""
                        UPDATE sentinel_message_logs
                        SET is_warned = TRUE, is_hate_speech = :is_hate
                        WHERE chat_id = :cid AND tg_message_id = :mid
                    """),
                    {"is_hate": is_hate, "cid": group_id, "mid": message.message_id},
                )
                await db.execute(
                    text("""
                        UPDATE sentinel_members
                        SET warnings_count = warnings_count + 1,
                            hate_speech_count = hate_speech_count + :hate_inc
                        WHERE chat_id = :cid AND user_id = :uid
                    """),
                    {"hate_inc": 1 if is_hate else 0, "cid": group_id, "uid": user.id},
                )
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
            text_snippet=(msg_text or "[media]")[:500],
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
