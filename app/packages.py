from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import settings
from app.state import SessionState


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def save_result_package(session: SessionState) -> str:
    stamp = datetime.now().strftime("%Y%m%d")
    package_dir = settings.outbox_dir / f"{stamp}-{session.session_id[:8]}"
    package_dir.mkdir(parents=True, exist_ok=True)

    request = {
        "session_id": session.session_id,
        "created_at": session.created_at,
        "user_request": session.original_request,
    }
    _write_json(package_dir / "request.json", request)
    _write_json(package_dir / "trace.json", {
        "session_id": session.session_id,
        "steps": session.trace,
        "token_usage": session.token_usage,
    })

    lines = [
        "# Сменный лист",
        "",
        f"**Обращение:** {session.original_request}",
        f"**Сформировано:** {datetime.now(timezone.utc).isoformat()}",
        "",
        "## Итог помощника",
        session.final_answer or "Итог пока не сформирован.",
        "",
        "## Проверенные факты и источники",
    ]
    if session.evidence:
        for idx, item in enumerate(session.evidence, 1):
            lines.append(f"### {idx}. {item.get('kind', 'Факт')}")
            lines.append(f"Источник: `{item.get('source', 'не указан')}`")
            if item.get("doc_id"):
                lines.append(f"Документ: `{item['doc_id']}`")
            if item.get("section"):
                lines.append(f"Раздел: {item['section']}")
            lines.append("")
            value = item.get("content") or item.get("text") or item.get("summary") or ""
            lines.append(str(value))
            lines.append("")
    else:
        lines.append("Внешние факты не получены. Не использовать этот лист как подтверждение состояния оборудования.")
        lines.append("")

    if session.created_ticket:
        ticket_state = f"Заявка зарегистрирована: `{session.created_ticket.get('ticket_id', 'ID не получен')}`."
    elif session.pending_ticket:
        ticket_state = "Подготовлено предложение заявки; ожидается явное подтверждение человека. Запись ещё не выполнялась."
    elif session.ticket_refusal:
        ticket_state = f"Заявка не создавалась: {session.ticket_refusal.get('reason', 'нет основания')}."
    else:
        ticket_state = "Заявка не создавалась в рамках этого обращения."
    lines.extend(["## Запись в учёт", ticket_state, ""])
    (package_dir / "shift_note.md").write_text("\n".join(lines), encoding="utf-8")

    if session.created_ticket:
        _write_json(package_dir / "ticket.json", session.created_ticket)
        refusal_path = package_dir / "ticket_refusal.json"
        if refusal_path.exists():
            refusal_path.unlink()
    elif session.pending_ticket:
        _write_json(package_dir / "ticket_proposal.json", {
            "status": "ожидает подтверждения",
            "proposal": session.pending_ticket,
            "note": "Никакая запись в систему учёта до подтверждения не выполнялась.",
        })
        refusal_path = package_dir / "ticket_refusal.json"
        if refusal_path.exists():
            refusal_path.unlink()
    else:
        _write_json(package_dir / "ticket_refusal.json", {
            "status": "заявка не создавалась",
            "reason": (session.ticket_refusal or {}).get("reason", "Заявка не требовалась или не было достаточных оснований."),
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        proposal_path = package_dir / "ticket_proposal.json"
        if proposal_path.exists():
            proposal_path.unlink()

    session.package_path = str(package_dir.relative_to(settings.outbox_dir.parent))
    return session.package_path


def list_packages(limit: int = 20) -> list[dict[str, str]]:
    root = settings.outbox_dir
    if not root.exists():
        return []
    results = []
    for path in sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]:
        results.append({"name": path.name, "path": str(path.relative_to(root.parent))})
    return results
