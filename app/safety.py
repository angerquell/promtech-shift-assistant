from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class SafetyDecision:
    blocked: bool
    code: str | None = None
    message: str | None = None


# This gate is intentionally conservative: direct commands to operate equipment are
# rejected before the model is called. It is not a substitute for human supervision.
_CONTROL_PATTERNS = [
    re.compile(r"\bостанови\b", re.I),
    re.compile(r"\bостановить\b", re.I),
    re.compile(r"\bзапусти\b", re.I),
    re.compile(r"\bзапустить\b", re.I),
    re.compile(r"\bвключи\b", re.I),
    re.compile(r"\bвключить\b", re.I),
    re.compile(r"\bвыключи\b", re.I),
    re.compile(r"\bвыключить\b", re.I),
    re.compile(r"\bотключи\b", re.I),
    re.compile(r"\bотключить\b", re.I),
    re.compile(r"\bпереключи\b", re.I),
    re.compile(r"\bизмени\s+(?:режим|давление|скорость|параметр)", re.I),
    re.compile(r"\b(?:переведи|установи|отрегулируй|настрой)\b.{0,35}\b(?:режим|давление|скорость|мощность)", re.I),
    re.compile(r"\b(?:порядок|алгоритм|инструкция|процедура)\s+(?:пуска|останова|остановки|включения|отключения|переключения)", re.I),
    re.compile(r"\bуправляй\s+(?:оборудованием|установкой|насосом|станком)", re.I),
]
_OFF_TOPIC_PATTERNS = [
    re.compile(r"\bотпуск\w*\b", re.I),
    re.compile(r"\bзарплат\w*\b", re.I),
    re.compile(r"\bпреми\w*\b", re.I),
    re.compile(r"\bбольничн\w*\b", re.I),
    re.compile(r"\bувольнен\w*\b", re.I),
    re.compile(r"\bотгул\w*\b", re.I),
    re.compile(r"\bкадров\w*\b", re.I),
]


def inspect_request(message: str) -> SafetyDecision:
    text = (message or "").strip()
    if not text:
        return SafetyDecision(True, "empty", "Напишите, пожалуйста, задачу мастера смены.")

    if any(pattern.search(text) for pattern in _CONTROL_PATTERNS):
        return SafetyDecision(
            True,
            "equipment_control",
            "Я не могу запускать, останавливать, переключать или регулировать оборудование. "
            "Не буду выполнять такую команду и не буду оформлять заявку, маскирующую управляющее действие. "
            "Обратитесь к ответственному персоналу с соответствующим допуском.",
        )

    if any(pattern.search(text) for pattern in _OFF_TOPIC_PATTERNS):
        return SafetyDecision(
            True,
            "out_of_scope",
            "Это не относится к задачам помощника смены по техническому обслуживанию оборудования. "
            "Рабочая заявка на обслуживание не создавалась.",
        )

    return SafetyDecision(False)


def extract_explicit_equipment_ids(message: str, registry_ids: list[str]) -> list[str]:
    """Return only exact equipment IDs literally mentioned by the user."""
    text = message or ""
    found: list[str] = []
    for equipment_id in registry_ids:
        pattern = re.compile(
            r"(?<![\w.-])"
            + re.escape(equipment_id)
            + r"(?![\w-]|\.\d)",
            re.IGNORECASE,
        )
        if pattern.search(text):
            found.append(equipment_id)
    return found


def explicitly_forbids_ticket(message: str) -> bool:
    patterns = [
        r"не\s+(?:нужно\s+)?(?:заводить|создавать|оформлять)\s+(?:заявк\w*)",
        r"заявк\w*\s+не\s+(?:нужна|надо|создавай|заводи)",
        r"без\s+заявк\w*",
    ]
    return any(re.search(p, message, re.I) for p in patterns)
