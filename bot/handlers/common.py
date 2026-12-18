"""Меню, справка, просмотр подписки, привязка существующего nickname."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.db import database
from bot.keyboards import back_to_menu_kb, menu_kb, subscribe_kb
from bot.services import (
    NicknameTakenError,
    attach_existing_subscription,
    get_subscription_info,
    subscription_message,
)
from bot.states import WaitingNickname
from bot.xui_client import XUIError
from bot.config import settings
from bot.handlers.broadcast import admin_menu_kb
from bot.scheduler import scheduler, check_4d_reminders

logger = logging.getLogger(__name__)
router = Router(name="common")

WELCOME_TEXT = (
    "🔐 <b>5mdVPN</b> — VPN-сервис для быстрого и комфортного доступа к сервисам.\n\n"
    "Выбери действие в меню ниже."
)

GUIDE_TEXT = (
    "🔧 <b>Инструкция по подключению</b>\n\n"
    "1. Скачай Happ с официального сайта www.happ.su для твоей системы.\n"
    "2. Скопируй ссылку подписки из раздела «Подписка».\n"
    "3. В Happ нажми «Вставить из буфера обмена».\n"
    "4. Нажми большую кнопку включения.\n\n"
    "↻ Периодически обновляй подписку кнопкой со значком обновления.\n\n"
    "💛 Поддержать проект можно любой суммой по номеру для оплаты."
)

ABOUT_TEXT = (
    "Бот для управления доступом к VPN-серверу.\n"
    "Минимум действий: нажал — подключил.\n"
    "По вопросам пишите админу: @l_5meowdmt_l"
)


async def show_subscription_ui(bot, chat_id: int, tg_id: int, edit: bool = False, message_id: int | None = None):
    """Общий вывод экрана «Подписка» (edit=True — редактировать существующее сообщение)."""
    info = await get_subscription_info(tg_id)
    text = subscription_message(info)
    kb = subscribe_kb(has_subscription=info.exists).as_markup()
    if edit and message_id:
        try:
            await bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=text, reply_markup=kb)
            return
        except Exception:  # сообщение не изменилось / слишком старое
            pass
    await bot.send_message(chat_id=chat_id, text=text, reply_markup=kb)


# ---------------- команды ----------------

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await database.upsert_user_on_start(
        tg_id=message.from_user.id,
        username=message.from_user.username or message.from_user.first_name,
        chat_id=message.chat.id,
    )
    await message.answer(WELCOME_TEXT, reply_markup=menu_kb().as_markup())


@router.message(Command("menu"))
async def cmd_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(WELCOME_TEXT, reply_markup=menu_kb().as_markup())


# ---------------- коллбэки меню ----------------

@router.callback_query(F.data == "menu:back")
async def cb_back(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await cb.message.edit_text(WELCOME_TEXT, reply_markup=menu_kb().as_markup())
    await cb.answer()


@router.callback_query(F.data == "menu:guide")
async def cb_guide(cb: CallbackQuery) -> None:
    await cb.message.edit_text(GUIDE_TEXT, reply_markup=back_to_menu_kb().as_markup())
    await cb.answer()


@router.callback_query(F.data == "menu:about")
async def cb_about(cb: CallbackQuery) -> None:
    await cb.message.edit_text(ABOUT_TEXT, reply_markup=back_to_menu_kb().as_markup())
    await cb.answer()


@router.callback_query(F.data == "sub:show")
async def cb_show_subscription(cb: CallbackQuery) -> None:
    await show_subscription_ui(
        cb.bot, cb.message.chat.id, cb.from_user.id, edit=True, message_id=cb.message.message_id
    )
    await cb.answer()


# ---------------- привязка существующей подписки ----------------

@router.callback_query(F.data == "link:start")
async def cb_link_start(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(WaitingNickname.state)
    await cb.message.answer(
        "Введи свой текущий nickname из VPN-клиента.\n"
        'Пример: "Server-1~Nickname"\n\nОтмена — /menu'
    )
    await cb.answer()


@router.message(WaitingNickname.state, F.text)
async def msg_link_nickname(message: Message, state: FSMContext) -> None:
    nickname = message.text.strip()
    try:
        info = await attach_existing_subscription(message.from_user.id, nickname)
    except NicknameTakenError as e:
        await message.answer(f"❌ {e}\n\nМожешь ввести другой никнейм или отменить через /menu.")
        return
    except ValueError as e:
        await message.answer(f"❌ {e}\nПопробуй ещё раз или отмени через /menu.")
        return
    except XUIError as e:
        logger.warning("Привязка nickname не удалась: %s", e)
        await message.answer(
            f"❌ {e}\nЕсли ты уверен в имени — напиши админу @l_5meowdmt_l."
        )
        await state.clear()
        return
    await state.clear()
    await message.answer(subscription_message(info), reply_markup=subscribe_kb(True).as_markup())


@router.message(StateFilter(WaitingNickname.state), ~F.text)
async def msg_link_invalid(message: Message) -> None:
    await message.answer("Ожидается текстовый nickname. Для отмены — /menu")


# -------------------Админ команды----------------------
@router.message(Command("admin"), F.from_user.id == settings.admin_id)
async def cmd_admin(message: Message) -> None:
    await message.answer(
        "🛠 <b>Админ-панель</b>",
        reply_markup=admin_menu_kb().as_markup(),
    )

@router.message(Command("run_reminder"), F.from_user.id == settings.admin_id)
async def cmd_run_reminder(message: Message) -> None:
    """Принудительно запустить проверку напоминаний прямо сейчас."""
    await message.answer("Запускаю проверку напоминаний вручную...")
    await check_4d_reminders(message.bot)
    await message.answer("Готово.")

@router.message(Command("test_scheduler"), F.from_user.id == settings.admin_id)
async def cmd_test_scheduler(message: Message) -> None:
    jobs = scheduler.get_jobs() if scheduler.running else []
    lines = [f"Running: {scheduler.running}", f"Jobs: {len(jobs)}"]
    for j in jobs:
        lines.append(f"  - {j.id}: next_run={j.next_run_time}")
    await message.answer("\n".join(lines))