"""Загрузка конфигурации из .env (единственный источник настроек)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(
            f"Переменная окружения {name!r} не задана. "
            f"Скопируйте .env.example в .env и заполните значения."
        )
    return value


def _parse_int_list(raw: str) -> list[int]:
    return [int(x) for x in raw.replace(" ", "").split(",") if x]


@dataclass(frozen=True)
class Settings:
    # Telegram
    bot_token: str = field(default_factory=lambda: _required("BOT_TOKEN"))
    admin_id: int = field(default_factory=lambda: int(_required("ADMIN_ID")))

    # x-ui panel
    panel_url: str = field(default_factory=lambda: _required("PANEL_URL").rstrip("/"))
    panel_user: str = field(default_factory=lambda: _required("PANEL_USER"))
    panel_password: str = field(default_factory=lambda: _required("PANEL_PASSWORD"))
    inbound_ids: list[int] = field(default_factory=lambda: _parse_int_list(_required("INBOUND_IDS")))

    # Ссылка подписки: SUB_URL/<subId>
    sub_url: str = field(default_factory=lambda: _required("SUB_URL").rstrip("/"))

    # База данных
    db_path: str = os.getenv("DB_PATH", "main_db.db")

    # Тарифы: тариф -> (месяцев, цена в рублях)
    tariffs: dict[str, tuple[int, int]] = field(
        default_factory=lambda: {
            "1m": (1, 150),
            "3m": (3, 450),
            "6m": (6, 900),
            "12m": (12, 1800),
        }
    )

    # Папка для скриншотов оплаты
    payment_dir: str = os.getenv("PAYMENT_DIR", "payment_photo")

    # Номер карты для оплаты
    card_number: str = field(default_factory=lambda: _required("CARD_NUMBER"))


settings = Settings()
