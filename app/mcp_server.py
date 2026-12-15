from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from mcp.server.mcpserver import MCPServer

from app.approval import verify_approval_signature

ROOT_DIR = Path(__file__).resolve().parents[1]
load_dotenv(ROOT_DIR / ".env")
DATA_DIR = Path(os.getenv("DATA_DIR", str(ROOT_DIR / "data")))
if not DATA_DIR.is_absolute():
    DATA_DIR = (ROOT_DIR / DATA_DIR).resolve()
OUTBOX_DIR = Path(os.getenv("OUTBOX_DIR", str(ROOT_DIR / "outbox")))
if not OUTBOX_DIR.is_absolute():
    OUTBOX_DIR = (ROOT_DIR / OUTBOX_DIR).resolve()
REGISTRY_PATH = DATA_DIR / "equipment_registry.json"
STATUS_PATH = DATA_DIR / "equipment_status.json"
TICKETS_PATH = DATA_DIR / "tickets.jsonl"
_write_lock = threading.Lock()

server = MCPServer(
    "promtech-equipment-and-tickets",
    version="1.0.0",
    instructions=(
        "Учебный MCP-контур ПромТех. Читает реестр и оперативные статусы оборудования. "
        "Инструмент записи создаёт только заявку на техническое обслуживание и вызывается "
        "backend только после явного подтверждения человека. Управление оборудованием запрещено."
    ),
)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Не найден файл учёта: {path.name}")
    return json.loads(path.read_text(encoding="utf-8"))


def _registry_map() -> dict[str, str]:
    payload = _read_json(REGISTRY_PATH)
    return {str(item["id"]): str(item["name"]) for item in payload.get("equipment", [])}


@server.tool()
def get_equipment_registry() -> dict[str, Any]:
    """Вернуть точный список допустимых кодов и наименований оборудования ПромТех."""
    try:
        registry = _registry_map()
        return {"ok": True, "equipment": [{"id": k, "name": v} for k, v in registry.items()]}
    except Exception as exc:
        return {"ok": False, "error": f"Ошибка чтения реестра: {exc}"}


@server.tool()
def get_equipment_status(equipment_id: str) -> dict[str, Any]:
    """Получить оперативный статус оборудования по точному коду из реестра."""
    try:
        registry = _registry_map()
        if equipment_id not in registry:
            return {"ok": False, "found": False, "equipment_id": equipment_id, "error": "Код отсутствует в реестре ПромТех. Не подбирать похожую единицу."}
        payload = _read_json(STATUS_PATH)
        status = next((x for x in payload.get("equipment", []) if x.get("id") == equipment_id), None)
        if status is None:
            return {"ok": False, "found": False, "equipment_id": equipment_id, "error": "Для оборудования нет оперативной записи статуса."}
        return {
            "ok": True,
            "found": True,
            "equipment": {"id": equipment_id, "name": registry[equipment_id], **status},
            "source": str(STATUS_PATH.relative_to(ROOT_DIR)),
            "updated_at": payload.get("updated_at"),
        }
    except Exception as exc:
        return {"ok": False, "found": False, "equipment_id": equipment_id, "error": f"Ошибка чтения учёта: {exc}"}


@server.tool()
def create_ticket(
    equipment_id: str,
    issue_summary: str,
    priority: str = "обычный",
    justification: str = "",
    confirmation_id: str = "",
    approval_token: str = "",
) -> dict[str, Any]:
    """Создать заявку на ТО. Backend вызывает инструмент только после подтверждения человека."""
    try:
        registry = _registry_map()
        if equipment_id not in registry:
            return {"ok": False, "error": "Нельзя создать заявку: код отсутствует в реестре."}
        if not issue_summary.strip():
            return {"ok": False, "error": "Нельзя создать пустую заявку."}
        if priority not in {"низкий", "обычный", "высокий", "критичный"}:
            priority = "обычный"
        if not confirmation_id.strip():
            return {"ok": False, "error": "Отсутствует идентификатор подтверждения человека."}
        proposal = {
            "equipment_id": equipment_id,
            "issue_summary": issue_summary.strip(),
            "priority": priority,
            "justification": justification.strip(),
        }
        secret = os.getenv("MCP_APPROVAL_SECRET", "")
        if not verify_approval_signature(confirmation_id, proposal, secret, approval_token):
            return {"ok": False, "error": "Нет действительного подтверждения человека. Запись запрещена."}

        ticket = {
            "ticket_id": f"PT-{datetime.now(timezone.utc):%Y%m%d}-{uuid.uuid4().hex[:8].upper()}",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "equipment_id": equipment_id,
            "equipment_name": registry[equipment_id],
            "issue_summary": issue_summary.strip(),
            "priority": priority,
            "justification": justification.strip(),
            "confirmation_id": confirmation_id,
            "status": "зарегистрирована",
            "source": "MCP create_ticket; локальная учебная система учёта",
        }
        TICKETS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _write_lock:
            with TICKETS_PATH.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(ticket, ensure_ascii=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        return {"ok": True, "ticket": ticket, "stored_at": str(TICKETS_PATH.relative_to(ROOT_DIR))}
    except Exception as exc:
        return {"ok": False, "error": f"Ошибка регистрации заявки: {exc}"}


if __name__ == "__main__":
    host = os.getenv("MCP_HOST", "127.0.0.1")
    port = int(os.getenv("MCP_PORT", "8765"))
    server.run(
        transport="streamable-http",
        host=host,
        port=port,
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
    )
