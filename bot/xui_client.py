"""Асинхронный клиент API панели x-ui (v3/v4 совместимый).

Особенности реализации:
- Авторизация POST /login: пароль отправляется как sha256(password + session_id),
  где session_id берётся из куки "session" страницы логина. Ответ устанавливает
  сессионную куку, дальше httpx сам подставляет её во все запросы.
- Куки живут в постоянном httpx.AsyncClient; при протухании сессии выполняется
  автоматический ретрай после повторного логина.
- expiryTime в x-ui хранится в миллисекундах; 0 означает бессрочный клиент.
- totalGB в байтах; limitIp: 0 = без ограничений.
"""
from __future__ import annotations

import hashlib
import logging
import re
import secrets as pysecrets
import uuid as _uuid
from datetime import datetime, timezone

import httpx

from bot.config import settings

logger = logging.getLogger(__name__)


class XUIError(Exception):
    """Любая ошибка взаимодействия с панелью."""

class XUIClient:
    def __init__(self) -> None:
        # Добавляем базовые заголовки для обхода примитивных bot-checks
        self._client = httpx.AsyncClient(
            base_url=settings.panel_url,
            timeout=httpx.Timeout(20.0),
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Referer": f"{settings.panel_url}",
                "Accept": "application/json, text/plain, */*",
                "Authorization": "Bearer wFuim1Z61DH5TkFcs1YSgAjk4KmfT1vq11sZy6421C9WPi0R"
            }
        )
        self._logged_in = False

    # ---------------- внутреннее ----------------

    async def _login(self) -> None:
        # ШАГ 1: Инициализация сессии и получение CSRF-токена
        # Путь "" или "csrf-token" БЕЗ ведущего слеша, чтобы добавиться к base_url
        resp_init = await self._client.get("")
        resp_init.raise_for_status()

        csrf_token = None
        # Попытка получить токен из специализированного эндпоинта (есть в новых версиях)
        resp_csrf = await self._client.get("csrf-token")
        if resp_csrf.status_code == 200:
            try:
                data = resp_csrf.json()
                csrf_token = data.get("obj") or data.get("token")
            except ValueError:
                pass

        # Фоллбэк: парсинг из HTML главной страницы, если эндпоинт не сработал
        if not csrf_token:
            match = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', resp_init.text)
            if match:
                csrf_token = match.group(1)

        if not csrf_token:
            raise XUIError("Не удалось получить CSRF-токен. Проверь base_url и версию панели.")

        # ШАГ 2: Отправка логина с CSRF-токеном и form-data (НЕ json!)
        resp = await self._client.post(
            "login",  # <-- ВАЖНО: НЕТ ведущего слеша!
            data={"username": settings.panel_user, "password": settings.panel_password},
            headers={"X-CSRF-Token": csrf_token}  # <-- ВАЖНО: заголовок для обхода 403
        )


        if resp.status_code != 200:
            raise XUIError(f"Логин вернул HTTP {resp.status_code}: {resp.text[:200]}")

        try:
            body = resp.json()
        except ValueError:
            raise XUIError(f"Некорректный ответ при логине (не JSON): {resp.text[:200]}")

        if not body.get("success"):
            msg = body.get("msg", "unknown")
            if "too many failed attempts" in str(msg).lower():
                raise XUIError(f"Панель блокирует логин: {msg}. Подождите ~5 минут.")
            raise XUIError(f"Ошибка логина: {msg}")

        self._logged_in = True
        logger.info("x-ui: успешный логин в панель")


    @staticmethod
    def _check(body: dict, action: str) -> dict:
        if not body.get("success"):
            raise XUIError(f"{action}: {body.get('msg', 'panel returned failure')}")
        return body


    async def _request(self, method: str, path: str, **kwargs) -> dict:
        if not self._logged_in:
            await self._login()

        # Для методов, изменяющих данные, в строгих версиях также может требоваться CSRF
        if method.upper() in ("POST", "PUT", "DELETE"):
            # Здесь потребуется логика обновления CSRF-токена, если сессия долгая
            pass

        resp = await self._client.request(method, path, **kwargs)

        if resp.status_code in (401, 403) or "/login" in str(resp.url):
            logger.warning("x-ui: сессия протухла или доступ запрещен, повторный логин")
            self._logged_in = False
            await self._login()
            resp = await self._client.request(method, path, **kwargs)

        if resp.status_code >= 400:
            raise XUIError(f"{method} {path} -> HTTP {resp.status_code}: {resp.text[:200]}")

        try:
            return resp.json()
        except ValueError:
            raise XUIError(f"{method} {path}: ответ не является JSON. Получено: {resp.text[:200]}")


    # ---------------- публичный API ----------------

    async def close(self) -> None:
        await self._client.aclose()

    async def get_client(self, email: str) -> dict | None:
        """Вернуть ПЛОСКИЙ объект клиента или None, если не найден.

        В 3x-ui v3 GET /clients/get/{email} отдаёт obj как обёртку
        {"client": {...}, "inboundIds": [...], "usedTraffic": ...}.
        Разворачиваем, чтобы .get("expiryTime") и остальные поля работали.
        """
        body = await self._request("GET", f"/panel/api/clients/get/{email}")

        if not body.get("success"):
            msg = str(body.get("msg", "")).lower()
            if "not found" in msg:  # "record not found" — клиента нет, это не ошибка
                return None
            raise XUIError(f"get_client: {body.get('msg', 'panel returned failure')}")

        obj = body.get("obj")
        if not obj:
            return None

        # v3 /clients/get: obj = {"client": {...}, "inboundIds": [...], ...}
        if isinstance(obj, dict) and isinstance(obj.get("client"), dict):
            client = dict(obj["client"])
            client["inboundIds"] = obj.get("inboundIds", [])
            return client

        # запасной путь: уже плоский клиент (напр. если возьмёшь данные из /clients/list)
        return obj

    async def client_exists(self, email: str) -> bool:
        return await self.get_client(email) is not None

    async def add_client(
        self,
        email: str,
        tg_id: int,
        expiry_ms: int,
        total_gb: int = 0,
        limit_ip: int = 0,
        flow: str = "xtls-rprx-vision",
    ) -> str:
        """Создать клиента на всех настроенных inbound. Возвращает subId."""
        sub_id = pysecrets.token_urlsafe(12)[:16]
        payload = {
            "client": {
                "email": email,
                # uuid нужен для vmess-инбаундов, password — для trojan/anytls,
                # панель сама проигнорирует ненужные поля
                "uuid": str(_uuid.uuid4()),
                "password": pysecrets.token_urlsafe(10),
                "subId": sub_id,
                "totalGB": total_gb,
                "expiryTime": expiry_ms,
                "tgId": int(tg_id),
                "limitIp": limit_ip,
                "flow": flow,
                "enable": True,
            },
            "inboundIds": settings.inbound_ids,
        }

        self._check(
            await self._request("POST", "/panel/api/clients/add", json=payload),
            "add_client",
        )
        return sub_id

    async def update_client(
        self,
        email: str,
        *,
        expiry_ms: int | None = None,
        enable: bool | None = None,
        tg_id: int | None = None,
        sub_id: str | None = None,
        total_gb: int | None = None,
        limit_ip: int | None = None,
        flow: str | None = None,
    ) -> None:
        """Частичное обновление клиента.

        Контракт update отличается от GET: не эхоим GET-объект целиком,
        а собираем payload из белого списка полей с нужными типами.
        """
        current = await self.get_client(email)
        if current is None:
            raise XUIError(f"Клиент {email!r} не найден в панели")

        # Диагностика контракта: имена и типы полей GET (без значений/credential).
        logger.debug(
            "update_client GET fields: %s",
            {k: type(v).__name__ for k, v in current.items()},
        )

        # id — строковый credential (uuid/password), не числовой PK из GET.
        raw_id = current.get("id")
        if isinstance(raw_id, str) and raw_id:
            client_id = raw_id
        else:
            client_id = str(current.get("uuid") or current.get("password") or "")
        if not client_id:
            raise XUIError(
                f"update_client: не найден credential для {email!r}. "
                f"Поля GET: {sorted(current)}"
            )

        payload = {
            "id": client_id,
            "email": email,
            "enable": bool(current.get("enable", True)),
            "expiryTime": int(current.get("expiryTime") or 0),
            "totalGB": int(current.get("totalGB") or 0),
            "limitIp": int(current.get("limitIp") or 0),
            "tgId": int(current.get("tgId") or 0),
            "subId": current.get("subId") or "",
            "reset": int(current.get("reset") or 0),
            "flow": current.get("flow") or "",
            "inboundIds": settings.inbound_ids,
        }

        if expiry_ms is not None:
            payload["expiryTime"] = expiry_ms
        if enable is not None:
            payload["enable"] = enable
        if tg_id is not None:
            payload["tgId"] = int(tg_id)
        if sub_id is not None:
            payload["subId"] = sub_id
        if total_gb is not None:
            payload["totalGB"] = total_gb
        if limit_ip is not None:
            payload["limitIp"] = limit_ip
        if flow is not None:
            payload["flow"] = flow

        self._check(
            await self._request("POST", f"/panel/api/clients/update/{email}", json=payload),
            "update_client",
        )

    async def del_client(self, email: str) -> None:
        self._check(
            await self._request("POST", f"/panel/api/clients/del/{email}"),
            "del_client",
        )


# ---------- вспомогательные функции времени ----------

def to_ms(dt: datetime) -> int:
    """datetime -> unix-миллисекунды UTC."""
    return int(dt.timestamp() * 1000)


def from_ms(ms: int) -> datetime | None:
    if not ms:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def format_expiry(ms: int) -> str:
    dt = from_ms(ms)
    if dt is None:
        return "♾️ Безлимит"
    return dt.astimezone(timezone.utc).strftime("%d.%m.%Y")


xui = XUIClient()
