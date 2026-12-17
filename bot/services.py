"""Бизнес-логика: выдача и продление подписок поверх x-ui API и БД."""
from __future__ import annotations

import logging
import re
import secrets as pysecrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import aiosqlite
from bot.config import settings
from bot.db import database
from bot.xui_client import XUIError, format_expiry, from_ms, to_ms, xui

logger = logging.getLogger(__name__)

# nickname пользователя: только латиница/цифры/дефис, 3-20 символов
_NICK_RE = re.compile(r"^[A-Za-z0-9_-]{3,20}$")

SUPPORT_CONTACT = "@l_5meowdmt_l"

class NicknameTakenError(ValueError):
    """Никнейм уже привязан к другому Telegram-аккаунту в БД бота."""

MONTH_DAYS = 31  # календарная грубая оценка месяца; можно заменить на dateutil.relativedelta


@dataclass
class SubscriptionInfo:
    exists: bool
    email: str = ""
    sub_link: str = ""
    enabled: bool = False
    expiry_ms: int = 0

    @property
    def expiry_text(self) -> str:
        return format_expiry(self.expiry_ms)

    @property
    def days_left(self) -> int | None:
        dt = from_ms(self.expiry_ms)
        if dt is None:
            return None
        return max((dt - datetime.now(timezone.utc)).days, 0)


def sanitize_nick(raw: str) -> str:
    """Превратить имя пользователя в безопасный никнейм клиента."""
    nick = re.sub(r"[^A-Za-z0-9_-]", "", raw or "")[:12]
    if len(nick) < 3:
        nick = "user"
    return nick


async def issue_new_subscription(tg_id: int, username: str | None, months: int) -> SubscriptionInfo:
    """Создать нового клиента в панели (или продлить уже привязанного) и записать в БД."""
    user = await database.get_user(tg_id)
    existing_email = (user or {}).get("email")
    print(user, existing_email)

    if existing_email:
        # у пользователя уже есть клиент — просто продлеваем его
        return await extend_subscription(tg_id, months)

    base = sanitize_nick(username or f"tg{tg_id}")
    email = base
    # гарантируем уникальность имени: оно не должно быть занято другим tg_id в БД или существовать в панели
    while True:
        holder = await database.get_user_by_email(email)
        if holder is not None and holder["tg_id"] != tg_id:
            email = f"{base}-{pysecrets.token_hex(2)}"
            continue
        if await xui.client_exists(email):
            email = f"{base}-{pysecrets.token_hex(2)}"
            continue
        break

    now = datetime.now(timezone.utc)
    expiry = to_ms(now + timedelta(days=MONTH_DAYS * months))

    sub_id = await xui.add_client(email=email, tg_id=tg_id, expiry_ms=expiry)
    await database.save_subscription(tg_id, email, sub_id, expiry)
    return await get_subscription_info(tg_id)


async def extend_subscription(tg_id: int, months: int) -> SubscriptionInfo:
    """Продлить существующую подписку.

    Точка отсчёта: текущий expiryTime из ПАНЕЛИ (источник истины),
    если он в будущем; иначе — сейчас.
    """
    user = await database.get_user(tg_id)
    if not user or not user.get("email"):
        raise XUIError("Подписка не найдена. Сначала оформите новую подписку.")

    panel_client = await xui.get_client(user["email"])
    if panel_client is None:
        raise XUIError("Ваш аккаунт не найден в панели. Обратитесь к поддержке.")

    current_expiry_ms = int(panel_client.get("expiryTime") or 0)
    now_ms = to_ms(datetime.now(timezone.utc))
    start_ms = max(current_expiry_ms, now_ms)
    new_expiry = from_ms(start_ms) + timedelta(days=MONTH_DAYS * months)
    new_expiry_ms = to_ms(new_expiry)

    await xui.update_client(user["email"], expiry_ms=new_expiry_ms, enable=True)

    sub_id = panel_client.get("subId") or user.get("sub_id") or ""
    await database.save_subscription(tg_id, user["email"], sub_id, new_expiry_ms)
    return await get_subscription_info(tg_id)


async def attach_existing_subscription(tg_id: int, nickname: str) -> SubscriptionInfo:
    """Привязать уже существующего клиента панели по его nickname."""
    nickname = nickname.strip()
    if not _NICK_RE.match(nickname):
        raise ValueError("Nickname может содержать только латиницу, цифры, _ и - (3-20 символов)")

    taken_msg = (
        "Этот никнейм уже есть в базе и привязан к другому аккаунту.\n"
        f"Если это твой никнейм — напиши в поддержку: {SUPPORT_CONTACT}"
    )

    # Никнейм занят другим пользователем бота — не тратим запрос к панели
    holder = await database.get_user_by_email(nickname)
    if holder is not None and holder["tg_id"] != tg_id:
        raise NicknameTakenError(taken_msg)

    panel_client = await xui.get_client(nickname)
    if panel_client is None:
        raise XUIError("Клиент с таким nickname не найден. Проверьте имя в VPN-клиенте.")

    expiry_ms = int(panel_client.get("expiryTime") or 0)
    sub_id = panel_client.get("subId") or ""
    try:
        await database.save_subscription(tg_id, nickname, sub_id, expiry_ms)
    except aiosqlite.IntegrityError:
        # Гонка: другой аккаунт занял никнейм между проверкой и UPDATE
        raise NicknameTakenError(taken_msg)
    return await get_subscription_info(tg_id)


async def get_subscription_info(tg_id: int) -> SubscriptionInfo:
    """Собрать инфо о подписке: сначала из БД, сверяясь с панелью при возможности."""
    user = await database.get_user(tg_id)
    if not user or not user.get("email"):
        return SubscriptionInfo(exists=False)

    email = user["email"]
    sub_id = user.get("sub_id") or ""
    expiry_ms = int(user.get("expiry_ms") or 0)
    enabled = True

    # Панель — источник истины. При недоступности работаем по данным БД.
    try:
        panel_client = await xui.get_client(email)
        if panel_client is not None:
            expiry_ms = int(panel_client.get("expiryTime") or 0)
            sub_id = panel_client.get("subId") or sub_id
            enabled = bool(panel_client.get("enable", True))
            await database.save_subscription(tg_id, email, sub_id, expiry_ms)
    except XUIError as e:
        logger.warning("Не удалось получить данные из панели (%s), показываю кэш БД", e)

    return SubscriptionInfo(
        exists=True,
        email=email,
        sub_link=f"{settings.sub_url}/{sub_id}" if sub_id else "",
        enabled=enabled,
        expiry_ms=expiry_ms,
    )


def subscription_message(info: SubscriptionInfo) -> str:
    if not info.exists:
        return (
            "📭 У тебя пока нет подписки.\n\n"
            "Нажми «Оформить подписку», чтобы выбрать тариф или подключи уже имеющуюся."
        )
    lines = [
        "ℹ️ Информация о твоей подписке:",
        "=" * 35,
        f"📧 Никнейм: {info.email}",
        f"🚨 Активен: {'✅ Да' if info.enabled else '❌ Нет'}",
        f"📅 Окончание: {info.expiry_text}",
    ]
    dl = info.days_left
    if dl is not None and dl <= 7:
        lines.append(f"⚠️ Осталось дней: {dl}")
    lines.append("=" * 35)
    if info.sub_link:
        lines.append(f"🔗 Ссылка подписки:\n{info.sub_link}")
    return "\n".join(lines)
