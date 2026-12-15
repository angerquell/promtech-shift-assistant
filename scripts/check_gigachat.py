from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402
from app.gigachat_client import get_access_token, is_configured  # noqa: E402


async def main() -> int:
    print("Проверка подключения к GigaChat")
    print(f"API endpoint: {settings.gigachat_base_url}")
    print(f"OAuth endpoint: {settings.gigachat_auth_url}")
    print(f"TLS verification: {'enabled' if settings.gigachat_verify_ssl_certs else 'DISABLED'}")

    if not is_configured():
        print("ОШИБКА: GIGACHAT_CREDENTIALS не задан в .env")
        return 2

    if settings.gigachat_ca_bundle:
        print(f"CA bundle: {settings.gigachat_ca_bundle}")
        if not settings.gigachat_ca_bundle.is_file():
            print("ОШИБКА: файл CA bundle не найден. Проверьте GIGACHAT_CA_BUNDLE в .env")
            return 2
    else:
        print("CA bundle: стандартное хранилище Python/certifi")

    try:
        await get_access_token(force_refresh=True)
    except Exception as exc:
        print("ПРОВЕРКА НЕ ПРОЙДЕНА")
        print(str(exc))
        return 1

    print("УСПЕХ: OAuth-токен получен. Сам токен не выводится.")
    print("Проверка подтверждает DNS/TLS/сеть и Authorization Key для OAuth.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
