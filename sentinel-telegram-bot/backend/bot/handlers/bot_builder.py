from typing import Dict, List
from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy import desc, select

from backend.ai.factory import get_ai_provider
from backend.config import settings
from backend.db.database import AsyncSessionLocal
from backend.db.models import ApprovedAdmin, CustomPlugin, Group
from backend.services.plugin_engine import PluginEngine

router = Router(name="bot_builder")


class BuilderStates(StatesGroup):
    chatting = State()
    choosing_mode = State()


async def _can_use_builder(user_id: int) -> bool:
    if user_id == settings.OWNER_ID:
        return True
    async with AsyncSessionLocal() as db:
        res = await db.execute(
            select(ApprovedAdmin).where(
                ApprovedAdmin.telegram_id == user_id,
                ApprovedAdmin.can_use_builder == True,
            )
        )
        return res.scalar_one_or_none() is not None


@router.message(Command("build"), F.chat.type == "private")
async def start_builder(message: Message, state: FSMContext):
    if not await _can_use_builder(message.from_user.id):
        await message.answer("⛔ Only the Group Owner or Approved Admins can use Sentinel's AI Bot Builder.")
        return

    await state.set_state(BuilderStates.chatting)
    await state.update_data(history=[], spec_summary="", plugin_blueprint=None)
    await message.answer(
        "🤖 <b>Sentinel AI Feature & Bot Builder Activated</b>\n\n"
        "Tell me in <b>Hindi, English, or Hinglish</b> what feature or bot you want to create.\n"
        "<i>Example: 'Har 2 ghante me ek random message pin kar do' or 'Create a welcome quiz bot'.</i>\n\n"
        "I will discuss the requirements with you first, then build it either <b>inside Sentinel</b> or as a <b>separate standalone bot (.zip)</b>.\n"
        "Send /cancel anytime to exit.",
        parse_mode="HTML",
    )


@router.message(Command("cancel"), F.chat.type == "private")
async def cancel_builder(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("✅ Builder session closed. You're back in normal Sentinel Owner Analyst mode.")


@router.message(BuilderStates.chatting, F.chat.type == "private", F.text)
async def builder_chat_turn(message: Message, state: FSMContext):
    data = await state.get_data()
    history: List[Dict[str, str]] = list(data.get("history", []))

    ai = get_ai_provider()
    await message.bot.send_chat_action(message.chat.id, "typing")
    result = await ai.builder_converse(message.text, history)

    history.append({"role": "user", "content": message.text})
    history.append({"role": "assistant", "content": result.get("reply", "")})

    await state.update_data(
        history=history[-12:],
        spec_summary=result.get("spec_summary", ""),
        plugin_blueprint=result.get("plugin_blueprint"),
    )

    if result.get("ready_to_build"):
        await state.set_state(BuilderStates.choosing_mode)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="⚡ Integrate Inside Sentinel", callback_data="builder:integrate")],
                [InlineKeyboardButton(text="📦 Create Separate Standalone Bot (.zip)", callback_data="builder:standalone")],
                [InlineKeyboardButton(text="✏️ Keep Refining Requirements", callback_data="builder:refine")],
            ]
        )
        await message.answer(
            f"{result.get('reply')}\n\n"
            f"<b>📋 Confirmed Blueprint:</b>\n<i>{result.get('spec_summary')}</i>\n\n"
            f"How would you like me to build this?",
            parse_mode="HTML",
            reply_markup=kb,
        )
    else:
        await message.answer(result.get("reply", "Tell me more about what you need."))


@router.callback_query(F.data.startswith("builder:"))
async def builder_mode_choice(callback: CallbackQuery, state: FSMContext, bot: Bot):
    choice = callback.data.split(":")[1]
    data = await state.get_data()
    spec_summary = data.get("spec_summary", "Custom Telegram Bot Feature")
    blueprint = data.get("plugin_blueprint")

    if choice == "refine":
        await state.set_state(BuilderStates.chatting)
        await callback.answer("Sure! Tell me what changes you want.")
        await callback.message.answer("Go ahead—tell me what adjustments you'd like to make.")
        return

    if choice == "integrate":
        await callback.answer("Integrating into Sentinel...")
        if not blueprint or not isinstance(blueprint, dict):
            await callback.message.answer(
                "This feature requires custom code outside Sentinel's built-in scheduler triggers. "
                "Generating a standalone bot ZIP for you instead..."
            )
            choice = "standalone"
        else:
            async with AsyncSessionLocal() as db:
                g_res = await db.execute(select(Group).order_by(desc(Group.updated_at)).limit(1))
                group = g_res.scalar_one_or_none()
                plugin = CustomPlugin(
                    name=blueprint.get("name", "AI Custom Automation"),
                    description=spec_summary,
                    group_id=group.id if group else settings.DEFAULT_GROUP_ID,
                    plugin_type=blueprint.get("plugin_type", "scheduled_message"),
                    config_json=blueprint,
                    enabled=True,
                    created_by=callback.from_user.id,
                )
                db.add(plugin)
                await db.commit()
                await db.refresh(plugin)

            engine: PluginEngine | None = getattr(bot, "plugin_engine", None)
            if engine:
                engine.schedule_plugin(plugin)

            await state.clear()
            await callback.message.answer(
                f"⚡ <b>Integrated Successfully Inside Sentinel!</b>\n\n"
                f"<b>Plugin:</b> {plugin.name}\n"
                f"<b>Type:</b> <code>{plugin.plugin_type}</code>\n"
                f"<b>Status:</b> Active & running 24/7. You can manage it in the Mini App → Community tab.",
                parse_mode="HTML",
            )
            return

    if choice == "standalone":
        await callback.answer("Coding standalone bot...")
        await callback.message.answer("⚙️ Writing clean Python (aiogram v3) code for your standalone bot...")
        ai = get_ai_provider()
        files = await ai.generate_standalone_bot_code(spec_summary)
        zip_bytes = PluginEngine.build_zip_bytes(files, folder_name="sentinel_generated_bot")
        doc = BufferedInputFile(zip_bytes, filename="sentinel_generated_bot.zip")
        await callback.message.answer_document(
            document=doc,
            caption=(
                "📦 <b>Your Standalone Telegram Bot is Ready!</b>\n\n"
                "Unzip it, add your new BotFather token to <code>.env</code>, and deploy to Railway or run locally."
            ),
            parse_mode="HTML",
        )
        await state.clear()
