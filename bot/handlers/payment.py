"""Оформление и продление подписки с подтверждением оплаты админом."""
from __future__ import annotations
import logging
import re

from datetime import datetime
from pathlib import Path

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, FSInputFile

from bot.config import settings
from bot.db import STATUS_PENDING, database
from bot.keyboards import extend_choose_kb, payment_choose_kb
from bot.states import WaitingScreenshot
from bot.handlers.common import *


logger = logging.getLogger(__name__)
router = Router(name="payment")

CARD_NUMBER = settings.card_number


def _payment_text(kind: str, months: int, price: int) -> str:
    action = "оформить новую подписку" if kind == "new" else "продлить подписку"
    return (
        f"💳 {action.capitalize() if kind == 'new' else action}: на <b>{months} мес.</b>\n"
        f"Стоимость: <b>{price} ₽</b>\n\n"
        f"Оплата переводом на карту:\n<code>{CARD_NUMBER}</code>\n\n"
        f"Комиссия при переводе возлагается на отправителя.\n"
        f"После оплаты отправь сюда <b>скриншот подтверждения</b>.\n"
        f"Подписка активируется после проверки платежа администратором.\n\n"
        f"❌ Отменить — /cancel"
    )


# ---------------- выбор тарифа ----------------

@router.callback_query(F.data == "pay:choose")
async def cb_pay_choose(cb: CallbackQuery) -> None:
    await cb.message.edit_text(
        "Выбери срок новой подписки:", reply_markup=payment_choose_kb().as_markup()
    )
    await cb.answer()


@router.callback_query(F.data == "ext:choose")
async def cb_ext_choose(cb: CallbackQuery) -> None:
    await cb.message.edit_text(
        "На какой срок продлить подписку:", reply_markup=extend_choose_kb().as_markup()
    )
    await cb.answer()


async def _select_tariff(cb: CallbackQuery, state: FSMContext, kind: str, tariff: str) -> None:
    months, price = settings.tariffs[tariff]
    await state.update_data(kind=kind, tariff=tariff, price=price)
    await state.set_state(WaitingScreenshot.state)
    await cb.message.answer(_payment_text(kind, months, price))
    await cb.answer()


@router.callback_query(F.data.startswith("pay:"))
async def cb_pay_tariff(cb: CallbackQuery, state: FSMContext) -> None:
    tariff = cb.data.split(":", 1)[1]
    if tariff not in settings.tariffs:
        await cb.answer("Неизвестный тариф", show_alert=True)
        return
    await _select_tariff(cb, state, kind="new", tariff=tariff)


@router.callback_query(F.data.startswith("ext:"))
async def cb_ext_tariff(cb: CallbackQuery, state: FSMContext) -> None:
    tariff = cb.data.split(":", 1)[1]
    if tariff not in settings.tariffs:
        await cb.answer("Неизвестный тариф", show_alert=True)
        return
    user = await database.get_user(cb.from_user.id)
    if not user or not user.get("email"):
        await cb.answer("Сначала оформи новую подписку", show_alert=True)
        return
    await _select_tariff(cb, state, kind="extend", tariff=tariff)


# ---------------- отмена действия ----------------

@router.message(WaitingScreenshot.state, F.text.in_({"/cancel", "/menu"}))
async def msg_cancel(message: Message, state: FSMContext) -> None:
    """Отмена ожидания скриншота. В БД ничего не чистим — там и нет ничего,
    потому что запись создаётся только после получения фото."""
    await state.clear()
    await message.answer(WELCOME_TEXT, reply_markup=menu_kb().as_markup())


# ---------------- скриншот оплаты ----------------

@router.message(WaitingScreenshot.state, ~F.photo)
async def msg_no_photo(message: Message) -> None:
    await message.answer("Жду <b>фото-скриншот</b> чека об оплате. Отмена — /cancel")


@router.message(WaitingScreenshot.state, F.photo)
async def msg_screenshot(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    kind = data.get("kind")
    tariff = data.get("tariff")
    price = data.get("price")
    if not kind or not tariff or price is None:
        await state.clear()
        await message.answer("Заявка не найдена. Начни заново через меню: /menu")
        return

    # скачиваем скриншот на диск
    SAVE_DIR = Path(settings.payment_dir)
    SAVE_DIR.mkdir(parents=True, exist_ok=True)
    photo = message.photo[-1]
    file = await message.bot.get_file(photo.file_id)
    safe_user = re.sub(r"[^\w-]", "", message.from_user.username or str(message.from_user.id))[:30]
    fname = f"{datetime.now():%Y-%m-%d_%H%M%S}_{safe_user}.jpg"
    destination = SAVE_DIR / fname
    print(destination)
    try:
        await message.bot.download_file(file.file_path, destination)
    except Exception as e:
        logger.exception("Не удалось сохранить скриншот")
        await message.answer(f"⚠️ Не удалось сохранить файл: {e}\nПопробуй ещё раз.")
        return

    # запись в БД ТОЛЬКО здесь, после успешного сохранения файла.
    payment_id = await database.create_payment(
        tg_id=message.from_user.id,
        kind=kind,
        tariff=tariff,
        price=price,
        photo_path=str(destination),
    )
    # Статус пользователя и тариф фиксируем тоже только сейчас.
    await database.set_pending_payment(message.from_user.id, tariff)

    months, _ = settings.tariffs[tariff]
    kind_txt = "новая подписка" if kind == "new" else "продление"

    # пересылаем админу на модерацию
    from bot.keyboards import admin_confirm_kb
    caption = (
        f"💰 Заявка #{payment_id} ({kind_txt})\n"
        f"User: {message.from_user.full_name} (id={message.from_user.id})\n"
        f"Тариф: {months} мес. — {price} ₽\n\n"
        f"Подтверди или отклони:"
    )
    try:
        ph = FSInputFile(destination)
        await message.bot.send_photo(
            chat_id=settings.admin_id,
            photo=ph,
            caption=caption,
            reply_markup=admin_confirm_kb(payment_id).as_markup(),
        )
    except Exception as e:
        logger.exception("Не удалось отправить фото админу, пробую текстом")
        try:
            await message.bot.send_message(
                chat_id=settings.admin_id,
                text=caption + f"\n\nФайл: {destination}",
                reply_markup=admin_confirm_kb(payment_id).as_markup(),
            )
        except Exception:
            logger.exception("Не удалось уведомить админа вообще")
            await message.answer(
                "⚠️ Скриншот получен, но доставить его админу не удалось. "
                "Напиши @l_5meowdmt_l напрямую."
            )
            return

    await state.clear()
    await message.answer(
        "✅ Скриншот отправлен администратору.\n"
        "Подписка активируется сразу после подтверждения оплаты — придёт уведомление."
    )