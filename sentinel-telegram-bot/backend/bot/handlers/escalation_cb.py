from datetime import datetime, timezone
from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery, ChatPermissions
from sqlalchemy import select

from backend.config import settings
from backend.db.database import AsyncSessionLocal
from backend.db.models import ApprovedAdmin, Escalation, Member

router = Router(name="escalation_cb")


async def _is_authorized(db, user_id: int) -> bool:
    if user_id == settings.OWNER_ID:
        return True
    res = await db.execute(select(ApprovedAdmin).where(ApprovedAdmin.telegram_id == user_id))
    return res.scalar_one_or_none() is not None


@router.callback_query(F.data.startswith("esc:"))
async def handle_escalation_decision(callback: CallbackQuery, bot: Bot):
    parts = callback.data.split(":")
    if len(parts) != 3:
        await callback.answer("Invalid action.", show_alert=True)
        return

    action, esc_id_str = parts[1], parts[2]
    esc_id = int(esc_id_str)

    async with AsyncSessionLocal() as db:
        if not await _is_authorized(db, callback.from_user.id):
            await callback.answer("⛔ Only the Owner or Approved Admins can take action.", show_alert=True)
            return

        esc = await db.get(Escalation, esc_id)
        if not esc:
            await callback.answer("Escalation not found.", show_alert=True)
            return

        m_res = await db.execute(
            select(Member).where(
                Member.group_id == esc.group_id,
                Member.telegram_id == esc.telegram_user_id,
            )
        )
        member = m_res.scalar_one_or_none()
        status_label = ""

        if action == "ban":
            try:
                await bot.ban_chat_member(chat_id=esc.group_id, user_id=esc.telegram_user_id)
            except Exception as e:
                await callback.answer(f"Telegram ban failed: {e}", show_alert=True)
                return
            esc.status = "APPROVED_BAN"
            if member:
                member.is_banned = True
                member.is_muted = False
                member.risk_tier = "BANNED"
                member.risk_score = 1.0
            status_label = "🔨 BANNED by Admin"

        elif action == "keep":
            esc.status = "KEPT_MUTED"
            status_label = "🔇 Kept Muted"

        elif action == "dismiss":
            try:
                await bot.restrict_chat_member(
                    chat_id=esc.group_id,
                    user_id=esc.telegram_user_id,
                    permissions=ChatPermissions(
                        can_send_messages=True,
                        can_send_audios=True,
                        can_send_documents=True,
                        can_send_photos=True,
                        can_send_videos=True,
                        can_send_other_messages=True,
                    ),
                )
            except Exception:
                pass
            esc.status = "DISMISSED"
            if member:
                member.is_muted = False
                member.risk_score = max(0.0, round(member.risk_score - 0.25, 2))
                member.risk_tier = "WATCHING" if member.risk_score >= 0.25 else "SAFE"
            status_label = "✅ Unmuted & Dismissed"

        esc.resolved_by = callback.from_user.id
        esc.resolved_at = datetime.now(timezone.utc)
        await db.commit()

    await callback.answer(status_label)
    if callback.message:
        try:
            await callback.message.edit_text(
                f"{callback.message.html_text}\n\n<b>Resolution:</b> {status_label} (by {callback.from_user.full_name})",
                parse_mode="HTML",
            )
        except Exception:
            pass
