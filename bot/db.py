"""Асинхронный слой работы с SQLite (aiosqlite).

Таблица users:
- tg_id      — идентификатор Telegram (PK)
- email      — имя клиента в x-ui (уникально)
- sub_id     — subId для ссылки подписки
- expiry_ms  — окончание подписки, unix-миллисекунды UTC (0 = нет)
- status     — none | pending_payment | active
- tariff     — выбранный тариф ("1m" и т.п.)
- chat_id    — чат, куда слать уведомление об оплате
- created_at / updated_at — служебные метки времени
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import aiosqlite

from bot.config import settings

logger = logging.getLogger(__name__)

STATUS_NONE = "none"
STATUS_PENDING = "pending_payment"
STATUS_ACTIVE = "active"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    tg_id       INTEGER PRIMARY KEY,
    username    TEXT,
    email       TEXT UNIQUE,
    sub_id      TEXT,
    expiry_ms   INTEGER DEFAULT 0,
    status      TEXT DEFAULT 'none',
    tariff      TEXT,
    chat_id     INTEGER,
    created_at  TEXT,
    updated_at  TEXT
);
CREATE TABLE IF NOT EXISTS payments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id       INTEGER NOT NULL,
    kind        TEXT NOT NULL,            -- new | extend
    tariff      TEXT NOT NULL,            -- "1m" | "3m" | ...
    price       INTEGER NOT NULL,         -- рублей
    photo_path  TEXT,
    status      TEXT DEFAULT 'pending',   -- pending | approved | rejected
    created_at  TEXT,
    decided_at  TEXT
);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        self._db: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self._db = await aiosqlite.connect(self.path)
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(_SCHEMA)
        await self._db.commit()
        logger.info("БД подключена: %s", self.path)

    async def close(self) -> None:
        if self._db:
            await self._db.close()
            self._db = None

    @property
    def db(self) -> aiosqlite.Connection:
        assert self._db is not None, "Database.connect() не вызван"
        return self._db

    # ---------------- users ----------------

    async def get_user(self, tg_id: int) -> dict | None:
        async with self.db.execute(
            "SELECT * FROM users WHERE tg_id = ?", (tg_id,)
        ) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

    async def get_user_by_email(self, email: str) -> dict | None:
        async with self.db.execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

    async def upsert_user_on_start(self, tg_id: int, username: str | None, chat_id: int) -> None:
        """Гарантирует существование записи о пользователе, ничего не перезаписывая."""
        now = _now_iso()
        await self.db.execute(
            """INSERT INTO users (tg_id, username, chat_id, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(tg_id) DO UPDATE SET username = excluded.username""",
            (tg_id, username, chat_id, now, now),
        )
        await self.db.commit()

    async def set_pending_payment(self, tg_id: int, tariff: str) -> None:
        await self.db.execute(
            "UPDATE users SET status = ?, tariff = ?, updated_at = ? WHERE tg_id = ?",
            (STATUS_PENDING, tariff, _now_iso(), tg_id),
        )
        await self.db.commit()

    async def clear_pending(self, tg_id: int) -> None:
        await self.db.execute(
            "UPDATE users SET status = ?, tariff = NULL, updated_at = ? WHERE tg_id = ?",
            (STATUS_NONE, _now_iso(), tg_id),
        )
        await self.db.commit()

    async def save_subscription(
        self, tg_id: int, email: str, sub_id: str, expiry_ms: int
    ) -> None:
        """Сохранить/обновить данные активной подписки (строка создаётся при /start)."""
        await self.db.execute(
            """UPDATE users SET email = ?, sub_id = ?, expiry_ms = ?, status = ?,
                              tariff = NULL, updated_at = ?
               WHERE tg_id = ?""",
            (email, sub_id, expiry_ms, STATUS_ACTIVE, _now_iso(), tg_id),
        )
        await self.db.commit()

    async def set_status(self, tg_id: int, status: str) -> None:
        await self.db.execute(
            "UPDATE users SET status = ?, updated_at = ? WHERE tg_id = ?",
            (status, _now_iso(), tg_id),
        )
        await self.db.commit()

    async def pending_users(self) -> list[dict]:
        async with self.db.execute(
            "SELECT * FROM users WHERE status = ?", (STATUS_PENDING,)
        ) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]

    # ---------------- payments ----------------

    async def create_payment(
        self, tg_id: int, kind: str, tariff: str, price: int, photo_path: str | None = None
    ) -> int:
        cur = await self.db.execute(
            """INSERT INTO payments (tg_id, kind, tariff, price, photo_path, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (tg_id, kind, tariff, price, photo_path, _now_iso()),
        )
        await self.db.commit()
        assert cur.lastrowid is not None
        return cur.lastrowid

    async def set_payment_photo(self, payment_id: int, photo_path: str) -> None:
        await self.db.execute(
            "UPDATE payments SET photo_path = ? WHERE id = ?", (photo_path, payment_id)
        )
        await self.db.commit()

    async def get_payment(self, payment_id: int) -> dict | None:
        async with self.db.execute(
            "SELECT * FROM payments WHERE id = ?", (payment_id,)
        ) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

    async def decide_payment(self, payment_id: int, status: str) -> None:
        await self.db.execute(
            "UPDATE payments SET status = ?, decided_at = ? WHERE id = ? AND status = 'pending'",
            (status, _now_iso(), payment_id),
        )
        await self.db.commit()


database = Database(settings.db_path)
