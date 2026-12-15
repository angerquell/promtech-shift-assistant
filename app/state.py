from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class SessionState:
    session_id: str
    original_request: str
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    trace: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    pending_ticket: dict[str, Any] | None = None
    created_ticket: dict[str, Any] | None = None
    ticket_refusal: dict[str, Any] | None = None
    final_answer: str = ""
    package_path: str | None = None
    explicit_equipment_ids: list[str] = field(default_factory=list)
    mentioned_equipment_tokens: list[str] = field(default_factory=list)
    ticket_forbidden: bool = False
    turn_count: int = 0
    input_items: list[Any] = field(default_factory=list)
    token_usage: dict[str, int] = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0})


SESSIONS: dict[str, SessionState] = {}
