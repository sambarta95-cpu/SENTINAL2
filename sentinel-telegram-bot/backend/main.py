import asyncio
import logging
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from aiogram import Bot

from backend.api.routes import router as api_router
from backend.bot.setup import create_dispatcher
from backend.config import settings
from backend.db.database import init_db
from backend.services.plugin_engine import PluginEngine

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
logger = logging.getLogger("sentinel")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    logger.info("Database initialized.")

    bot_task = None
    bot = None
    plugin_engine = None

    if settings.BOT_TOKEN:
        bot = Bot(token=settings.BOT_TOKEN)
        dp = create_dispatcher()
        plugin_engine = PluginEngine(bot)
        setattr(bot, "plugin_engine", plugin_engine)
        plugin_engine.start()
        await plugin_engine.load_all_plugins()

        async def _run_polling():
            logger.info("Starting Sentinel Telegram Bot polling...")
            await dp.start_polling(bot, handle_signals=False)

        bot_task = asyncio.create_task(_run_polling())
    else:
        logger.warning("BOT_TOKEN not set — running FastAPI dashboard server only.")

    yield

    if plugin_engine:
        plugin_engine.stop()
    if bot_task:
        bot_task.cancel()
    if bot:
        await bot.session.close()


app = FastAPI(title="Sentinel AI Telegram Super Bot", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)

DIST_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "miniapp", "dist")
if os.path.isdir(DIST_DIR):
    assets_dir = os.path.join(DIST_DIR, "assets")
    if os.path.isdir(assets_dir):
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}")
    async def serve_miniapp(full_path: str):
        return FileResponse(os.path.join(DIST_DIR, "index.html"))
