"""FSM-состояния: каждое действие — своё состояние, без конфликтов."""
from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class WaitingNickname(StatesGroup):
    """Пользователь вводит nickname существующего клиента."""
    state = State()


class WaitingScreenshot(StatesGroup):
    """Пользователь отправляет скриншот оплаты."""
    state = State()
