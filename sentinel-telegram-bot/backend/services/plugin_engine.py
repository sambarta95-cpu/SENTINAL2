import io
import logging
import random
import zipfile
from typing import Dict
from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import desc, select

from backend.db.database import AsyncSessionLocal
from backend.db.models import CustomPlugin, MessageLog

logger = logging.getLogger(__name__)


class PluginEngine:
    """Executes AI-built automations integrated inside Sentinel and packages standalone bots."""

    def __init__(self, bot: Bot):
        self.bot = bot
        self.scheduler = AsyncIOScheduler(timezone="UTC")

    def start(self):
        if not self.scheduler.running:
            self.scheduler.start()

    def stop(self):
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    async def load_all_plugins(self):
        async with AsyncSessionLocal() as db:
            res = await db.execute(select(CustomPlugin).where(CustomPlugin.enabled == True))
            for plugin in res.scalars().all():
                self.schedule_plugin(plugin)

    def schedule_plugin(self, plugin: CustomPlugin):
        job_id = f"plugin_{plugin.id}"
        if self.scheduler.get_job(job_id):
            self.scheduler.remove_job(job_id)

        if not plugin.enabled or not plugin.group_id:
            return

        cfg = plugin.config_json or {}
        interval = max(1, int(cfg.get("interval_minutes", 60)))

        if plugin.plugin_type == "scheduled_message":
            self.scheduler.add_job(
                self._run_scheduled_message,
                "interval",
                minutes=interval,
                id=job_id,
                args=[plugin.group_id, cfg.get("text", "Sentinel scheduled update.")],
            )
            logger.info("Scheduled plugin #%s (%s) every %s min", plugin.id, plugin.name, interval)

        elif plugin.plugin_type == "auto_pin_random":
            self.scheduler.add_job(
                self._run_auto_pin_random,
                "interval",
                minutes=interval,
                id=job_id,
                args=[plugin.group_id],
            )
            logger.info("Scheduled auto-pin plugin #%s (%s) every %s min", plugin.id, plugin.name, interval)

    async def _run_scheduled_message(self, group_id: int, text: str):
        try:
            await self.bot.send_message(chat_id=group_id, text=text)
        except Exception as e:
            logger.error("Failed running scheduled_message for group %s: %s", group_id, e)

    async def _run_auto_pin_random(self, group_id: int):
        try:
            async with AsyncSessionLocal() as db:
                res = await db.execute(
                    select(MessageLog)
                    .where(
                        MessageLog.group_id == group_id,
                        MessageLog.violation_category == "none",
                        MessageLog.telegram_message_id.isnot(None),
                    )
                    .order_by(desc(MessageLog.created_at))
                    .limit(30)
                )
                candidates = res.scalars().all()
            if not candidates:
                return
            chosen = random.choice(candidates)
            await self.bot.pin_chat_message(
                chat_id=group_id,
                message_id=chosen.telegram_message_id,
                disable_notification=True,
            )
        except Exception as e:
            logger.error("Failed running auto_pin_random for group %s: %s", group_id, e)

    @staticmethod
    def build_zip_bytes(files: Dict[str, str], folder_name: str = "sentinel_custom_bot") -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for fname, content in files.items():
                zf.writestr(f"{folder_name}/{fname}", content)
        return buf.getvalue()
