"""Точка входа VPN-бота 5mdVPN.

Запуск:  python main.py
(старый main_app.py больше не используется)
"""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from bot.config import settings
from bot.db import database
from bot.handlers import get_routers
from bot.xui_client import xui

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


async def main() -> None:
    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())

    for router in get_routers():
        dp.include_router(router)

    # startup/shutdown хуки: БД и httpx-клиент панели
    dp.startup.register(database.connect)
    dp.shutdown.register(database.close)
    dp.shutdown.register(xui.close)

    # Проверка связи с панелью при старте (не валит запуск при недоступности)
    try:
        await xui._login()
        logger.info("Панель x-ui доступна")
    except Exception as e:
        logger.warning("Панель x-ui пока недоступна: %s", e)

    logger.info("Бот запущен...")
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    finally:
        await xui.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        print("Бот остановлен.")
