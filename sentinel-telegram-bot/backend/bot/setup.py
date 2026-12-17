from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from backend.bot.middlewares import BurstVelocityMiddleware
from backend.bot.handlers import bot_builder, escalation_cb, group_monitor, owner_ai


def create_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp.message.middleware(BurstVelocityMiddleware())

    dp.include_router(bot_builder.router)
    dp.include_router(escalation_cb.router)
    dp.include_router(owner_ai.router)
    dp.include_router(group_monitor.router)
    return dp
