from typing import Dict, List
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo
from sqlalchemy import select

from backend.ai.factory import get_ai_provider
from backend.config import settings
from backend.db.database import AsyncSessionLocal
from backend.db.models import ApprovedAdmin, CustomPlugin
from backend.services.analytics import get_overview_payload

router = Router(name="owner_ai")

_owner_chat_memory: Dict[int, List[Dict[str, str]]] = {}


async def is_owner_or_approved(user_id: int) -> bool:
    if user_id == settings.OWNER_ID:
        return True
    async with AsyncSessionLocal() as db:
        res = await db.execute(select(ApprovedAdmin).where(ApprovedAdmin.telegram_id == user_id))
        return res.scalar_one_or_none() is not None


@router.message(Command("start", "dashboard"), F.chat.type == "private")
async def cmd_dashboard(message: Message):
    if not await is_owner_or_approved(message.from_user.id):
        await message.answer(
            "🛡️ <b>Sentinel AI Security System</b>\n"
            "This is a private super-bot. Ask the Group Owner to approve your access with <code>/approve_admin</code>.",
            parse_mode="HTML",
        )
        return

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🚀 Launch Sentinel Command Center",
                    web_app=WebAppInfo(url=settings.WEBAPP_URL),
                )
            ]
        ]
    )
    await message.answer(
        "🛡️ <b>Welcome back, Commander.</b>\n\n"
        "Sentinel is monitoring your community 24/7.\n"
        "• Tap below to open the futuristic <b>Mini App Dashboard</b>\n"
        "• Type any question in <b>Hindi, English, or Hinglish</b> to consult me about group health or members\n"
        "• Use <code>/build</code> to create new AI automations or standalone bots\n"
        "• Use <code>/approve_admin &lt;user_id&gt;</code> to grant another admin access",
        parse_mode="HTML",
        reply_markup=kb,
    )


@router.message(Command("approve_admin"), F.chat.type == "private")
async def cmd_approve_admin(message: Message):
    if message.from_user.id != settings.OWNER_ID:
        await message.answer("⛔ Only the Group Owner can approve new Sentinel admins.")
        return

    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("Usage: <code>/approve_admin &lt;telegram_user_id&gt;</code>", parse_mode="HTML")
        return

    target_id = int(parts[1])
    async with AsyncSessionLocal() as db:
        existing = await db.execute(select(ApprovedAdmin).where(ApprovedAdmin.telegram_id == target_id))
        if existing.scalar_one_or_none():
            await message.answer(f"User <code>{target_id}</code> is already an approved Sentinel admin.", parse_mode="HTML")
            return
        db.add(ApprovedAdmin(telegram_id=target_id, approved_by=message.from_user.id))
        await db.commit()

    await message.answer(
        f"✅ User <code>{target_id}</code> has been <b>approved</b>. They will now receive critical escalation alerts and can access Sentinel.",
        parse_mode="HTML",
    )


@router.message(Command("revoke_admin"), F.chat.type == "private")
async def cmd_revoke_admin(message: Message):
    if message.from_user.id != settings.OWNER_ID:
        await message.answer("⛔ Only the Group Owner can revoke Sentinel admins.")
        return

    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("Usage: <code>/revoke_admin &lt;telegram_user_id&gt;</code>", parse_mode="HTML")
        return

    target_id = int(parts[1])
    async with AsyncSessionLocal() as db:
        res = await db.execute(select(ApprovedAdmin).where(ApprovedAdmin.telegram_id == target_id))
        admin = res.scalar_one_or_none()
        if not admin:
            await message.answer("That user is not on the approved admins list.")
            return
        await db.delete(admin)
        await db.commit()

    await message.answer(f"🗑️ Access revoked for user <code>{target_id}</code>.", parse_mode="HTML")


@router.message(Command("admins"), F.chat.type == "private")
async def cmd_list_admins(message: Message):
    if not await is_owner_or_approved(message.from_user.id):
        return
    async with AsyncSessionLocal() as db:
        res = await db.execute(select(ApprovedAdmin))
        admins = res.scalars().all()
    if not admins:
        await message.answer("No additional admins approved yet. Use <code>/approve_admin &lt;id&gt;</code>.", parse_mode="HTML")
        return
    lines = [f"• <code>{a.telegram_id}</code> ({a.full_name or a.username or 'Approved Admin'})" for a in admins]
    await message.answer("🛡️ <b>Owner-Approved Sentinel Admins:</b>\n" + "\n".join(lines), parse_mode="HTML")


@router.message(Command("plugins"), F.chat.type == "private")
async def cmd_list_plugins(message: Message):
    if not await is_owner_or_approved(message.from_user.id):
        return
    async with AsyncSessionLocal() as db:
        res = await db.execute(select(CustomPlugin))
        plugins = res.scalars().all()
    if not plugins:
        await message.answer("No custom AI plugins active yet. Use <code>/build</code> to create one!", parse_mode="HTML")
        return
    lines = [f"• <b>{p.name}</b> [<code>{p.plugin_type}</code>] — {'🟢 ON' if p.enabled else '🔴 OFF'}" for p in plugins]
    await message.answer("⚡ <b>Active Sentinel AI Plugins:</b>\n" + "\n".join(lines), parse_mode="HTML")


@router.message(Command("health"), F.chat.type == "private")
async def cmd_health(message: Message):
    if not await is_owner_or_approved(message.from_user.id):
        return
    async with AsyncSessionLocal() as db:
        overview = await get_overview_payload(db)
    g = overview["group"]
    m = overview["metrics"]
    await message.answer(
        f"📊 <b>Sentinel Live Health Report</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>Group:</b> {g['title']}\n"
        f"<b>Community Health:</b> <b>{g['health_score']}/100</b>\n"
        f"<b>Users Monitored:</b> {m['users_monitored']}\n"
        f"👁️ Watching: {m['watching']} | 📈 Elevated: {m['elevated']} | 🚨 Critical: {m['critical']} | 🔨 Banned: {m['banned']}\n"
        f"<b>Pending Escalations:</b> {overview['pending_escalations_count']}",
        parse_mode="HTML",
    )


@router.message(F.chat.type == "private", F.text)
async def owner_ai_conversation(message: Message):
    if not await is_owner_or_approved(message.from_user.id):
        await message.answer("⛔ Private access restricted to the Group Owner and Approved Admins.")
        return

    uid = message.from_user.id
    await message.bot.send_chat_action(message.chat.id, "typing")

    async with AsyncSessionLocal() as db:
        overview = await get_overview_payload(db)

    history = _owner_chat_memory.get(uid, [])
    ai = get_ai_provider()
    reply = await ai.owner_chat(message.text, overview, history)

    history.append({"role": "user", "content": message.text})
    history.append({"role": "assistant", "content": reply})
    _owner_chat_memory[uid] = history[-10:]

    await message.answer(reply)
