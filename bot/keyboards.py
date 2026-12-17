"""Инлайн-клавиатуры бота."""
from __future__ import annotations

from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.config import settings


def _tariff_label(tariff: str) -> str:
    months, price = settings.tariffs[tariff]
    return f"{months} мес. — {price} ₽"


def menu_kb() -> InlineKeyboardBuilder:
    b = InlineKeyboardBuilder()
    b.button(text="📶 Подписка", callback_data="sub:show")
    b.button(text="🔧 Инструкция", callback_data="menu:guide")
    b.button(text="ℹ️ О боте", callback_data="menu:about")
    b.adjust(1)
    return b


def subscribe_kb(has_subscription: bool) -> InlineKeyboardBuilder:
    b = InlineKeyboardBuilder()
    if not has_subscription:
        b.button(text="➕ Оформить подписку", callback_data="pay:choose")
    else:
        b.button(text="🔄 Продлить подписку", callback_data="ext:choose")
        #b.button(text="✏️ Сменить nickname", callback_data="link:start")
    b.button(text="📎 Подключить имеющуюся", callback_data="link:start")
    b.button(text="◀️ Назад", callback_data="menu:back")
    b.adjust(1)
    return b


def _payment_kb(action_prefix: str) -> InlineKeyboardBuilder:
    b = InlineKeyboardBuilder()
    for tariff in settings.tariffs:
        b.button(text=_tariff_label(tariff), callback_data=f"{action_prefix}:{tariff}")
    b.button(text="◀️ Назад", callback_data="menu:back")
    b.adjust(2)
    return b


def payment_choose_kb() -> InlineKeyboardBuilder:
    return _payment_kb("pay")


def extend_choose_kb() -> InlineKeyboardBuilder:
    return _payment_kb("ext")


def admin_confirm_kb(payment_id: int) -> InlineKeyboardBuilder:
    b = InlineKeyboardBuilder()
    b.button(text="✅ Подтвердить", callback_data=f"adm:ok:{payment_id}")
    b.button(text="❌ Отклонить", callback_data=f"adm:no:{payment_id}")
    b.adjust(2)
    return b


def back_to_menu_kb() -> InlineKeyboardBuilder:
    b = InlineKeyboardBuilder()
    b.button(text="🏠 В меню", callback_data="menu:back")
    return b
