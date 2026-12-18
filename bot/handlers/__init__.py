"""Сборка роутеров бота."""
from __future__ import annotations

from aiogram import Router

from bot.handlers import admin, common, payment, broadcast


def get_routers() -> list[Router]:
    # Порядок важен: специфичные роутеры раньше общих.
    return [admin.router, payment.router, common.router, broadcast.router]
