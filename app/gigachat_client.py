from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

import httpx

from app.config import settings

_token: str | None = None
_token_expires_at: float = 0.0
_token_lock = asyncio.Lock()


def is_configured() -> bool:
    return bool(settings.gigachat_credentials.strip())


def _ssl_verify() -> bool | str:
    if settings.gigachat_ca_bundle:
        ca_bundle = settings.gigachat_ca_bundle
        if not ca_bundle.is_file():
            raise RuntimeError(
                "Файл GIGACHAT_CA_BUNDLE не найден: "
                f"{ca_bundle}. Проверьте путь в .env; для Git Bash удобно использовать "
                "GIGACHAT_CA_BUNDLE=./certs/russian_trusted_root_ca_pem.crt"
            )
        return str(ca_bundle)
    return settings.gigachat_verify_ssl_certs


def _exception_chain(exc: BaseException) -> str:
    """Return useful low-level transport details without exposing request headers."""
    parts: list[str] = []
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen and len(parts) < 5:
        seen.add(id(current))
        detail = str(current).strip()
        label = type(current).__name__
        parts.append(f"{label}: {detail}" if detail else label)
        current = current.__cause__ or current.__context__
    return " <- ".join(parts)


def _connection_error_message(service: str, exc: BaseException) -> str:
    detail = _exception_chain(exc)
    lowered = detail.casefold()
    if any(token in lowered for token in (
        "certificate_verify_failed", "certificate verify failed", "unknown ca",
        "self-signed certificate", "unable to get local issuer certificate",
    )):
        advice = (
            "Похоже, Python не доверяет сертификату GigaChat. Установите корневой сертификат НУЦ Минцифры "
            "и задайте GIGACHAT_CA_BUNDLE в .env. Инструкция: "
            "https://developers.sber.ru/docs/ru/gigachat/certificates"
        )
    elif any(token in lowered for token in (
        "getaddrinfo", "name or service not known", "temporary failure in name resolution",
        "name resolution", "nodename nor servname",
    )):
        advice = "Не удалось разрешить DNS-имя сервера. Проверьте интернет, DNS и VPN/прокси."
    elif any(token in lowered for token in ("timed out", "timeout", "winerror 10060")):
        advice = "Соединение истекло по тайм-ауту. Проверьте firewall, VPN/прокси и доступность порта 9443."
    elif any(token in lowered for token in ("proxy", "407")):
        advice = "Похоже, соединение блокирует или требует авторизации прокси. Проверьте настройки прокси."
    else:
        advice = "Проверьте интернет, DNS, VPN/прокси, firewall и доступность адреса GigaChat."
    return f"Не удалось подключиться к {service}. {advice} Низкоуровневая ошибка: {detail}"


async def get_access_token(force_refresh: bool = False) -> str:
    """Exchange the GigaChat Authorization Key for a short-lived access token."""
    global _token, _token_expires_at

    if not is_configured():
        raise RuntimeError(
            "Не настроен GigaChat. Укажите GIGACHAT_CREDENTIALS в файле .env. "
            "Это Authorization Key из проекта GigaChat API, а не Client Secret отдельно."
        )

    async with _token_lock:
        if not force_refresh and _token and time.time() < _token_expires_at - 60:
            return _token

        headers = {
            "Authorization": f"Basic {settings.gigachat_credentials.strip()}",
            "RqUID": str(uuid.uuid4()),
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        }
        data = {"scope": settings.gigachat_scope}
        try:
            async with httpx.AsyncClient(
                timeout=30.0,
                verify=_ssl_verify(),
                follow_redirects=True,
            ) as client:
                response = await client.post(settings.gigachat_auth_url, headers=headers, data=data)
        except httpx.ConnectError as exc:
            raise RuntimeError(_connection_error_message("сервису авторизации GigaChat", exc)) from exc
        except httpx.HTTPError as exc:
            raise RuntimeError(_connection_error_message("сервису авторизации GigaChat", exc)) from exc

        if response.status_code >= 400:
            detail = response.text[:700]
            if response.status_code in {401, 403}:
                raise RuntimeError(
                    "GigaChat отклонил Authorization Key. Проверьте GIGACHAT_CREDENTIALS и GIGACHAT_SCOPE. "
                    f"Ответ сервиса: {detail}"
                )
            raise RuntimeError(f"Не удалось получить токен GigaChat (HTTP {response.status_code}): {detail}")

        payload = response.json()
        access_token = payload.get("access_token")
        if not access_token:
            raise RuntimeError("GigaChat не вернул access_token при авторизации.")

        expires_at = payload.get("expires_at")
        try:
            expires_at_value = float(expires_at)
            if expires_at_value > 10**12:
                expires_at_value /= 1000.0
        except (TypeError, ValueError):
            expires_at_value = time.time() + 1800

        _token = str(access_token)
        _token_expires_at = max(time.time() + 60, expires_at_value)
        return _token


async def chat_completion(messages: list[dict[str, Any]], functions: list[dict[str, Any]]) -> dict[str, Any]:
    """Call the official GigaChat chat/completions REST endpoint."""
    token = await get_access_token()
    payload = {
        "model": settings.gigachat_model,
        "messages": messages,
        "functions": functions,
        "function_call": "auto",
        "temperature": settings.gigachat_temperature,
    }
    url = f"{settings.gigachat_base_url.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    async def _send(bearer: str) -> httpx.Response:
        request_headers = {**headers, "Authorization": f"Bearer {bearer}"}
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(settings.gigachat_timeout),
            verify=_ssl_verify(),
            follow_redirects=True,
        ) as client:
            return await client.post(url, headers=request_headers, json=payload)

    try:
        response = await _send(token)
        if response.status_code == 401:
            token = await get_access_token(force_refresh=True)
            response = await _send(token)
    except httpx.ConnectError as exc:
        raise RuntimeError(_connection_error_message("GigaChat API", exc)) from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(_connection_error_message("GigaChat API", exc)) from exc

    if response.status_code >= 400:
        detail = response.text[:1000]
        if response.status_code == 401:
            raise RuntimeError(f"GigaChat не принял токен доступа. Проверьте Authorization Key. {detail}")
        if response.status_code == 429:
            raise RuntimeError(f"Достигнута квота или ограничение частоты GigaChat API. {detail}")
        raise RuntimeError(f"GigaChat API вернул HTTP {response.status_code}: {detail}")

    data = response.json()
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"GigaChat вернул ответ без choices: {str(data)[:700]}")
    return data


def reset_token_cache() -> None:
    """Test helper: clear the in-memory token cache."""
    global _token, _token_expires_at
    _token = None
    _token_expires_at = 0.0
