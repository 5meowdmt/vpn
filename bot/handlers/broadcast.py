"""Админ-панель: массовая рассылка."""
from __future__ import annotations
import asyncio
import logging
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.exceptions import TelegramAPIError
from bot.config import settings
from bot.db import database
from bot.keyboards import back_to_menu_kb, InlineKeyboardBuilder

logger = logging.getLogger(__name__)
router = Router(name="broadcast")


class BroadcastStates(StatesGroup):
    choosing_target = State()
    waiting_for_message = State()
    confirming = State()


def broadcast_target_kb() -> InlineKeyboardBuilder:
    b = InlineKeyboardBuilder()
    b.button(text="👥 Всем пользователям", callback_data="bc:target:all")
    b.button(text="🟢 С активной подпиской", callback_data="bc:target:active")
    b.button(text="🔴 Без подписки / истекла", callback_data="bc:target:expired")
    b.button(text="◀️ Отмена", callback_data="bc:cancel")
    b.adjust(1)
    return b


def broadcast_confirm_kb() -> InlineKeyboardBuilder:
    b = InlineKeyboardBuilder()
    b.button(text="✅ Запустить рассылку", callback_data="bc:confirm")
    b.button(text="❌ Отмена", callback_data="bc:cancel")
    b.adjust(2)
    return b


def admin_menu_kb() -> InlineKeyboardBuilder:
    b = InlineKeyboardBuilder()
    b.button(text="📢 Массовая рассылка", callback_data="bc:start")
    b.adjust(1)
    return b


@router.callback_query(F.data == "bc:start", F.from_user.id == settings.admin_id)
async def cb_bc_start(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(BroadcastStates.choosing_target)
    await cb.message.answer(
        "📢 <b>Массовая рассылка</b>\n\nВыберите целевую аудиторию:",
        reply_markup=broadcast_target_kb().as_markup(),
    )
    await cb.answer()


@router.callback_query(F.data.startswith("bc:target:"), BroadcastStates.choosing_target)
async def cb_bc_target(cb: CallbackQuery, state: FSMContext) -> None:
    target = cb.data.split(":")[-1]
    await state.update_data(target=target)
    await state.set_state(BroadcastStates.waiting_for_message)

    names = {"all": "Всем", "active": "С активной подпиской", "expired": "Без подписки"}
    await cb.message.answer(
        f"Аудитория: <b>{names.get(target, target)}</b>.\n\n"
        "Отправьте текст (или фото с подписью) для рассылки. HTML-разметка поддерживается."
    )
    await cb.answer()


@router.message(BroadcastStates.waiting_for_message, F.from_user.id == settings.admin_id)
async def msg_bc_content(message: Message, state: FSMContext) -> None:
    await state.update_data(
        content_type=message.content_type,
        text=message.text or message.caption or "",
        photo=message.photo[-1].file_id if message.photo else None,
    )
    await state.set_state(BroadcastStates.confirming)

    preview = message.text or message.caption or "[только медиа]"
    await message.answer(
        f"Сообщение для рассылки:\n\n{preview}",
        reply_markup=broadcast_confirm_kb().as_markup(),
    )


@router.callback_query(F.data == "bc:confirm", BroadcastStates.confirming, F.from_user.id == settings.admin_id)
async def cb_bc_confirm(cb: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()

    users = await database.get_users_for_broadcast(data["target"])
    await cb.message.answer(f"🚀 Начинаю рассылку для {len(users)} пользователей...")

    success = failed = 0
    for user in users:
        chat_id = user["chat_id"] or user["tg_id"]
        try:
            if data["content_type"] == "photo" and data["photo"]:
                await cb.bot.send_photo(chat_id, data["photo"], caption=data["text"])
            else:
                await cb.bot.send_message(chat_id, data["text"])
            success += 1
        except TelegramAPIError as e:
            failed += 1
            logger.warning("Telegram API error for %s: %s", chat_id, e)
        except Exception as e:
            failed += 1
            logger.warning("Неожиданная ошибка %s: %s", chat_id, e)

        await asyncio.sleep(0.05)

    await cb.message.answer(
        f"🏁 Рассылка завершена.\n✅ Успешно: {success}\n❌ Ошибок: {failed}"
    )


@router.callback_query(F.data == "bc:cancel", F.from_user.id == settings.admin_id)
async def cb_bc_cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await cb.message.answer("Рассылка отменена.", reply_markup=back_to_menu_kb().as_markup())
    await cb.answer()