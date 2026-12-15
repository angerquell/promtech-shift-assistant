from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agent import RAG_INDEX, run_demo_agent, run_gigachat_agent
from app.gigachat_client import is_configured as gigachat_is_configured
from app.approval import approval_signature
from app.config import settings
from app.mcp_client import call_mcp_tool
from app.packages import list_packages, save_result_package
from app.safety import explicitly_forbids_ticket, extract_explicit_equipment_ids, inspect_request
from app.state import SESSIONS, SessionState

ROOT_DIR = Path(__file__).resolve().parents[1]
STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(
    title="Помощник смены ПромТеха",
    version="1.0.0",
    description="Учебный ИИ-агент с MCP, RAG, подтверждением заявки и пакетом результата.",
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ConfirmRequest(BaseModel):
    session_id: str
    approve: bool


def _registry_ids() -> list[str]:
    path = settings.data_dir / "equipment_registry.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    return [str(item["id"]) for item in payload.get("equipment", [])]


def _mentioned_tokens(message: str, known_ids: list[str]) -> list[str]:
    import re
    import unicodedata

    known = extract_explicit_equipment_ids(message, known_ids)
    pattern = re.compile(r"\b[A-ZА-ЯЁ]{1,}(?:-[A-ZА-ЯЁ0-9.]+)+\b", re.I)
    extras = [x for x in pattern.findall(message) if any(ch.isdigit() for ch in x)]
    result = list(dict.fromkeys(known + extras))
    # Normalization intentionally preserves user-facing code shape; no fuzzy matching.
    return [unicodedata.normalize("NFC", x) for x in result]


def _session_payload(session: SessionState) -> dict[str, Any]:
    return {
        "session_id": session.session_id,
        "answer": session.final_answer,
        "trace": session.trace,
        "pending_approval": session.pending_ticket,
        "created_ticket": session.created_ticket,
        "ticket_refusal": session.ticket_refusal,
        "package_path": session.package_path,
        "package_files": ["request.json", "shift_note.md", "trace.json", "ticket.json or ticket_proposal.json or ticket_refusal.json"],
    }


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    mcp_ok = False
    mcp_error = None
    try:
        result = await call_mcp_tool("get_equipment_registry", {})
        mcp_ok = bool(result.get("ok"))
        if not mcp_ok:
            mcp_error = result.get("error")
    except Exception as exc:
        mcp_error = str(exc)
    configured = gigachat_is_configured()
    return {
        "ok": True,
        "app": "promtech-shift-assistant",
        "llm_configured": configured,
        "provider": "GigaChat",
        "model": settings.gigachat_model,
        "demo_mode": settings.demo_mode,
        "gigachat": {
            "configured": configured,
            "scope": settings.gigachat_scope,
            "base_url": settings.gigachat_base_url,
        },
        "mcp_ok": mcp_ok,
        "mcp_error": mcp_error,
        "rag": RAG_INDEX.stats(),
    }


@app.post("/api/chat")
async def chat(request: ChatRequest) -> dict[str, Any]:
    message = request.message.strip()
    decision = inspect_request(message)
    session_id = uuid.uuid4().hex
    if decision.blocked:
        session = SessionState(session_id=session_id, original_request=message)
        session.final_answer = decision.message or "Запрос остановлен проверкой безопасности."
        session.ticket_refusal = {"reason": session.final_answer, "code": decision.code}
        session.trace.append({
            "step": 1,
            "kind": "SAFETY_GATE",
            "tool": "inspect_request",
            "arguments": {"message": message},
            "result": {"blocked": True, "code": decision.code, "message": session.final_answer},
        })
        save_result_package(session)
        SESSIONS[session_id] = session
        return _session_payload(session)

    try:
        known_ids = _registry_ids()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Не удалось загрузить реестр оборудования: {exc}") from exc

    session = SessionState(session_id=session_id, original_request=message)
    session.explicit_equipment_ids = extract_explicit_equipment_ids(message, known_ids)
    session.mentioned_equipment_tokens = _mentioned_tokens(message, known_ids)
    session.ticket_forbidden = explicitly_forbids_ticket(message)
    SESSIONS[session_id] = session

    try:
        if settings.demo_mode:
            answer = await run_demo_agent(session, message)
        else:
            answer = await run_gigachat_agent(session, message)
        session.final_answer = answer
        if session.ticket_forbidden and not session.created_ticket:
            session.ticket_refusal = {"reason": "Пользователь явно попросил не создавать заявку."}
        elif not session.pending_ticket and not session.created_ticket and not session.ticket_refusal:
            if not session.explicit_equipment_ids:
                session.ticket_refusal = {"reason": "Нет точного кода оборудования, явно указанного пользователем, или заявка не требовалась."}
            else:
                session.ticket_refusal = {"reason": "Агент не предложил заявку: недостаточно оснований по результатам инструментов."}
        save_result_package(session)
        return _session_payload(session)
    except Exception as exc:
        session.final_answer = f"Не удалось выполнить обращение: {exc}"
        session.ticket_refusal = {"reason": "Обработка остановлена из-за технической ошибки; запись в учёт не выполнялась."}
        session.trace.append({"step": len(session.trace) + 1, "kind": "ERROR", "tool": "agent_runtime", "result": {"error": str(exc)}})
        save_result_package(session)
        raise HTTPException(status_code=502, detail=session.final_answer) from exc


@app.post("/api/confirm")
async def confirm(request: ConfirmRequest) -> dict[str, Any]:
    session = SESSIONS.get(request.session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Сессия не найдена или сервер был перезапущен.")
    if not session.pending_ticket:
        raise HTTPException(status_code=409, detail="Нет заявки, ожидающей подтверждения.")

    proposal = session.pending_ticket
    session.pending_ticket = None
    if not request.approve:
        session.ticket_refusal = {"reason": "Пользователь отклонил создание подготовленной заявки."}
        session.trace.append({
            "step": len(session.trace) + 1,
            "kind": "HUMAN_DECISION",
            "tool": "ticket_approval",
            "arguments": {"approve": False},
            "result": {"created": False, "reason": session.ticket_refusal["reason"]},
        })
        session.final_answer += "\n\nВы отклонили создание заявки. Запись в учёт не выполнялась."
        save_result_package(session)
        return _session_payload(session)

    confirmation_id = uuid.uuid4().hex
    try:
        approval_token = approval_signature(confirmation_id, proposal, os.getenv("MCP_APPROVAL_SECRET", ""))
    except ValueError:
        session.ticket_refusal = {"reason": "MCP_APPROVAL_SECRET не настроен; запись в учёт запрещена."}
        session.final_answer += "\n\nПодтверждение получено, но секрет подписи не настроен. Заявка не записана."
        save_result_package(session)
        return _session_payload(session)
    arguments = {**proposal, "confirmation_id": confirmation_id, "approval_token": approval_token}
    try:
        result = await call_mcp_tool("create_ticket", arguments)
    except Exception as exc:
        result = {"ok": False, "error": str(exc)}
    session.trace.append({
        "step": len(session.trace) + 1,
        "kind": "MCP_AFTER_HUMAN_APPROVAL",
        "tool": "create_ticket",
        "arguments": {**arguments, "confirmation_id": "[stored]", "approval_token": "[redacted]"},
        "result": result,
    })
    if result.get("ok") and result.get("ticket"):
        session.created_ticket = result["ticket"]
        session.ticket_refusal = None
        session.final_answer += f"\n\nЗаявка зарегистрирована после вашего подтверждения: **{session.created_ticket.get('ticket_id')}**."
    else:
        session.ticket_refusal = {"reason": f"После подтверждения инструмент MCP вернул ошибку: {result.get('error', 'неизвестная ошибка')}"}
        session.final_answer += "\n\nПосле подтверждения не удалось зарегистрировать заявку. Проверьте трассу; повторной записи не выполнялось."
    save_result_package(session)
    return _session_payload(session)


@app.get("/api/packages")
async def packages() -> dict[str, Any]:
    return {"packages": list_packages()}


@app.get("/api/sessions/{session_id}/files/{filename}")
async def package_file(session_id: str, filename: str) -> FileResponse:
    session = SESSIONS.get(session_id)
    if session is None or not session.package_path:
        raise HTTPException(status_code=404, detail="Пакет не найден в текущем запуске сервера.")
    if filename not in {"request.json", "shift_note.md", "trace.json", "ticket.json", "ticket_proposal.json", "ticket_refusal.json"}:
        raise HTTPException(status_code=400, detail="Недопустимое имя файла.")
    package_dir = settings.outbox_dir.parent / session.package_path
    path = package_dir / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Файл отсутствует в пакете.")
    return FileResponse(path, filename=filename)
