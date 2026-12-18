"""Фоновые задачи: напоминания об окончании подписки."""
from __future__ import annotations
import logging
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from bot.db import database
from bot.xui_client import format_expiry

logger = logging.getLogger(__name__)
scheduler = AsyncIOScheduler(timezone="UTC")


def _build_reminder_text(expiry_ms: int) -> str:
    date_str = format_expiry(expiry_ms)
    return (
        "⚠️ <b>Ваша подписка скоро истекает</b>\n\n"
        f"Дата окончания: <b>{date_str}</b>\n"
        "До завершения осталось менее 4 дней.\n\n"
        "Чтобы не потерять доступ, продлите подписку в меню бота:\n"
        "👉 «📶 Подписка» → «🔄 Продлить подписку»\n\n"
        "По всем вопросам: @l_5meowdmt_l"
    )


async def check_4d_reminders(bot: Bot) -> None:
    logger.info("scheduler: запуск проверки напоминаний за 4 дня")
    try:
        users = await database.get_users_for_4d_reminder()
    except Exception as e:
        logger.exception("scheduler: ошибка запроса к БД: %s", e)
        return

    if not users:
        logger.info("scheduler: пользователей для напоминания нет")
        return

    sent = failed = 0
    for user in users:
        chat_id = user["chat_id"] or user["tg_id"]
        try:
            await bot.send_message(chat_id, _build_reminder_text(user["expiry_ms"]))
            await database.mark_4d_reminder_sent(user["tg_id"])
            sent += 1
        except TelegramAPIError as e:
            await database.mark_4d_reminder_sent(user["tg_id"])
            failed += 1
            logger.warning("scheduler: %s недоступен: %s", user["tg_id"], e)
        except Exception as e:
            logger.exception("scheduler: ошибка %s: %s", user["tg_id"], e)
            failed += 1

    logger.info("scheduler: отправлено %d, ошибок %d", sent, failed)


def setup_scheduler(bot: Bot) -> None:
    """Запускает ежедневную проверку в 10:00 UTC."""
    if scheduler.running:
        logger.warning("scheduler: уже запущен, пропускаем повторный старт")
        return

    scheduler.add_job(
        check_4d_reminders,
        trigger="cron",
        hour=3,
        minute=0,
        args=[bot],
        id="daily_4d_reminder",
        replace_existing=True,
    )
    scheduler.start()
    logger.info(
        "scheduler: планировщик запущен. Задачи: %s",
        [j.id for j in scheduler.get_jobs()],
    )


def shutdown_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("scheduler: планировщик остановлен")