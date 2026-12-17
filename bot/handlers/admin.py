"""Админ-панель: подтверждение/отклонение платежей."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.types import CallbackQuery

from bot.config import settings
from bot.db import database
from bot.services import extend_subscription, issue_new_subscription, get_subscription_info, subscription_message
from bot.xui_client import XUIError

logger = logging.getLogger(__name__)
router = Router(name="admin")


@router.callback_query(F.data.startswith("adm:"), F.from_user.id == settings.admin_id)
async def cb_admin_decision(cb: CallbackQuery) -> None:
    _, decision, pid_raw = cb.data.split(":")
    payment_id = int(pid_raw)

    payment = await database.get_payment(payment_id)
    if payment is None:
        await cb.answer("Заявка не найдена", show_alert=True)
        return
    if payment["status"] != "pending":
        await cb.answer(f"Заявка уже обработана ({payment['status']})", show_alert=True)
        return

    tg_id = payment["tg_id"]
    tariff = payment["tariff"]
    months, _price = settings.tariffs[tariff]
    user = await database.get_user(tg_id)

    if decision == "ok":
        try:
            if payment["kind"] == "new" and not (user or {}).get("email"):
                info = await issue_new_subscription(
                    tg_id=tg_id, username=(user or {}).get("username"), months=months
                )
            else:
                info = await extend_subscription(tg_id=tg_id, months=months)
        except XUIError as e:
            logger.exception("Активация подписки не удалась")
            await cb.answer(f"Ошибка панели: {e}", show_alert=True)
            return

        await database.decide_payment(payment_id, "approved")
        chat_id = (user or {}).get("chat_id") or tg_id
        try:
            await cb.bot.send_message(
                chat_id=chat_id,
                text=(
                    "🎉 <b>Оплата подтверждена!</b> Подписка активирована.\n\n"
                    + subscription_message(info)
                ),
            )
        except Exception:
            logger.warning("Не удалось уведомить пользователя %s", tg_id)
        await cb.message.edit_reply_markup(reply_markup=None)
        await cb.message.answer(f"✅ Заявка #{payment_id} подтверждена (user id={tg_id}).")
    else:
        await database.decide_payment(payment_id, "rejected")
        await database.clear_pending(tg_id)
        chat_id = (user or {}).get("chat_id")
        if chat_id:
            try:
                await cb.bot.send_message(
                    chat_id=chat_id,
                    text="❌ Оплата не подтверждена. Если платил(а) — напиши @l_5meowdmt_l.",
                )
            except Exception:
                pass
        await cb.message.edit_reply_markup(reply_markup=None)
        await cb.message.answer(f"🚫 Заявка #{payment_id} отклонена.")

    await cb.answer()
