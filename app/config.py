from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[1]
load_dotenv(ROOT_DIR / ".env")


def _path_from_env(name: str, default: str) -> Path:
    value = Path(os.getenv(name, default)).expanduser()
    return value if value.is_absolute() else (ROOT_DIR / value).resolve()


@dataclass
class Settings:
    gigachat_credentials: str = os.getenv("GIGACHAT_CREDENTIALS", "")
    gigachat_scope: str = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")
    gigachat_model: str = os.getenv("GIGACHAT_MODEL", "GigaChat-3-Ultra")
    gigachat_base_url: str = os.getenv("GIGACHAT_BASE_URL", "https://api.giga.chat/v1")
    gigachat_auth_url: str = os.getenv(
        "GIGACHAT_AUTH_URL", "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
    )
    gigachat_temperature: float = float(os.getenv("GIGACHAT_TEMPERATURE", "0.2"))
    gigachat_timeout: float = float(os.getenv("GIGACHAT_TIMEOUT", "90"))
    gigachat_verify_ssl_certs: bool = os.getenv("GIGACHAT_VERIFY_SSL_CERTS", "true").strip().lower() not in {
        "0", "false", "no", "off"
    }
    gigachat_ca_bundle: Path | None = (
        _path_from_env("GIGACHAT_CA_BUNDLE", "") if os.getenv("GIGACHAT_CA_BUNDLE", "").strip() else None
    )
    app_host: str = os.getenv("APP_HOST", "127.0.0.1")
    app_port: int = int(os.getenv("APP_PORT", "8000"))
    mcp_host: str = os.getenv("MCP_HOST", "127.0.0.1")
    mcp_port: int = int(os.getenv("MCP_PORT", "8765"))
    mcp_url: str = os.getenv("MCP_URL", "http://127.0.0.1:8765/mcp")
    data_dir: Path = _path_from_env("DATA_DIR", "./data")
    outbox_dir: Path = _path_from_env("OUTBOX_DIR", "./outbox")
    max_agent_steps: int = max(2, min(int(os.getenv("MAX_AGENT_STEPS", "10")), 20))
    demo_mode: bool = os.getenv("DEMO_MODE", "0").strip().lower() in {"1", "true", "yes", "on"}


settings = Settings()
