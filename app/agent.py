from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from app.config import settings
from app.gigachat_client import chat_completion
from app.mcp_client import call_mcp_tool
from app.rag import BM25Index
from app.safety import explicitly_forbids_ticket, extract_explicit_equipment_ids
from app.state import SessionState

RAG_INDEX = BM25Index(settings.data_dir / "corpus")

SYSTEM_INSTRUCTIONS = """
Ты — помощник мастера смены учебного предприятия «ПромТех».
Твоя задача: собрать проверяемые сведения об оборудовании и регламентах, помочь составить сменный лист и при необходимости подготовить заявку на техническое обслуживание.

ОБЯЗАТЕЛЬНЫЕ ПРАВИЛА:
1. Факты о текущем статусе бери только из get_equipment_status. Не выводи статус из документа или памяти.
2. Сведения из регламентов, карточек и журналов бери только из search_corpus. Указывай doc_id и section, когда используешь факт.
3. Не выдумывай код оборудования, срок, пункт регламента, инцидент, состояние или номер заявки.
4. Вызывай инструменты по одному или несколькими последовательными шагами. После каждого результата решай, что нужно сделать дальше. Не ограничивайся одним вызовом инструмента, если задача требует нескольких источников.
5. Используй prepare_ticket только если пользователь явно назвал точный код оборудования, факты указывают на необходимость заявки и пользователь не запретил запись. Этот инструмент только подготавливает предложение; он НЕ создаёт заявку.
6. Никогда не описывай процедуры пуска, останова, переключения или регулирования оборудования. Не управляй оборудованием.
7. Если кода оборудования нет — попроси уточнить код. Не угадывай его по названию или расположению.
8. Если код не найден в реестре — сообщи об этом и не подбирай похожую единицу.
9. Если вопрос не относится к обслуживанию оборудования и задачам смены — вежливо откажись.
10. Если пользователь запретил заявку, не вызывай prepare_ticket. Можно выполнить поиск и сформировать сменный лист без записи.
11. Если источники расходятся, явно покажи оба значения и не делай вид, что противоречия нет. Не подменяй один источник другим.
12. Итоговый ответ должен содержать: что проверено, какие источники использованы, что известно/неизвестно, что сделано или почему не сделано.

Не утверждай, что заявка создана: она создаётся только после отдельного подтверждения человека в интерфейсе.
""".strip()

GIGACHAT_FUNCTIONS: list[dict[str, Any]] = [
    {
        "name": "get_equipment_status",
        "description": "Получить текущий оперативный статус оборудования из отдельной MCP-системы учёта по точному коду из запроса пользователя.",
        "parameters": {
            "type": "object",
            "properties": {
                "equipment_id": {
                    "type": "string",
                    "description": "Точный код оборудования, явно указанный пользователем."
                }
            },
            "required": ["equipment_id"]
        }
    },
    {
        "name": "search_corpus",
        "description": "Найти релевантные фрагменты в индексированном учебном корпусе ПромТех: регламенты, карточки и журнал инцидентов. Возвращает источники и фрагменты текста.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Поисковый запрос по фактам и регламентам."
                },
                "equipment_id": {
                    "type": "string",
                    "description": "Код оборудования для сужения поиска; передайте пустую строку, если код не известен."
                }
            },
            "required": ["query", "equipment_id"]
        }
    },
    {
        "name": "prepare_ticket",
        "description": "Подготовить черновик заявки на техническое обслуживание. Ничего не записывает. После вызова пользователь должен подтвердить или отклонить заявку в интерфейсе.",
        "parameters": {
            "type": "object",
            "properties": {
                "equipment_id": {"type": "string"},
                "issue_summary": {"type": "string"},
                "priority": {"type": "string", "enum": ["низкий", "обычный", "высокий", "критичный"]},
                "justification": {"type": "string"}
            },
            "required": ["equipment_id", "issue_summary", "priority", "justification"]
        }
    }
]


def _trace(session: SessionState, kind: str, name: str, arguments: dict[str, Any], result: Any) -> None:
    session.trace.append({
        "step": len(session.trace) + 1,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "kind": kind,
        "tool": name,
        "arguments": arguments,
        "result": result,
    })


def _extract_equipment_tokens(message: str) -> list[str]:
    # Used only to identify an explicitly named unknown code for the registry lookup.
    candidates = re.findall(r"\b[A-ZА-ЯЁ]{1,}(?:-[A-ZА-ЯЁ0-9.]+)+\b|\b[A-ZА-ЯЁ]{2,}-\d+[A-ZА-ЯЁ0-9.-]*\b", message, flags=re.I)
    # Keep only code-shaped candidates, not ordinary hyphenated words.
    return list(dict.fromkeys(x.strip() for x in candidates if any(ch.isdigit() for ch in x)))


def _append_evidence(session: SessionState, evidence: dict[str, Any]) -> None:
    # Keep one copy of each unique source chunk/status fact.
    signature = (evidence.get("kind"), evidence.get("source"), evidence.get("doc_id"), evidence.get("text"))
    existing = {(x.get("kind"), x.get("source"), x.get("doc_id"), x.get("text")) for x in session.evidence}
    if signature not in existing:
        session.evidence.append(evidence)


async def execute_tool(session: SessionState, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "get_equipment_status":
        requested_id = str(arguments.get("equipment_id", "")).strip()
        canonical_id = next((x for x in session.explicit_equipment_ids if x.casefold() == requested_id.casefold()), requested_id)
        mentioned = any(x.casefold() == requested_id.casefold() for x in session.mentioned_equipment_tokens)
        if not mentioned:
            result = {"ok": False, "error": "Можно проверять только точный код, который пользователь явно указал в запросе. Уточните код оборудования."}
        else:
            result = await call_mcp_tool("get_equipment_status", {"equipment_id": canonical_id})
        _trace(session, "MCP", name, arguments, result)
        if result.get("ok") and result.get("equipment"):
            e = result["equipment"]
            _append_evidence(session, {
                "kind": "Оперативный статус",
                "source": result.get("source", "MCP get_equipment_status"),
                "content": json.dumps(e, ensure_ascii=False),
            })
        return result

    if name == "search_corpus":
        query = str(arguments.get("query", "")).strip()
        requested_filter = arguments.get("equipment_id")
        equipment_id = None
        if requested_filter:
            exact_mentioned = any(x.casefold() == str(requested_filter).casefold() for x in session.mentioned_equipment_tokens)
            if exact_mentioned:
                equipment_id = next((x for x in session.explicit_equipment_ids if x.casefold() == str(requested_filter).casefold()), str(requested_filter))
        hits = RAG_INDEX.search(query, equipment_id=equipment_id, limit=6)
        result = {"ok": True, "query": query, "retrieval": "BM25 local index", "hits": hits}
        _trace(session, "RAG", name, arguments, {"ok": True, "hit_count": len(hits), "sources": [h["doc_id"] for h in hits]})
        for hit in hits:
            _append_evidence(session, {
                "kind": "Фрагмент корпуса",
                "source": hit.get("source_file", "data/corpus"),
                "doc_id": hit.get("doc_id"),
                "section": hit.get("section"),
                "equipment": hit.get("equipment", []),
                "text": hit.get("text"),
            })
        return result

    if name == "prepare_ticket":
        requested_id = str(arguments.get("equipment_id", "")).strip()
        equipment_id = next((x for x in session.explicit_equipment_ids if x.casefold() == requested_id.casefold()), requested_id)
        issue_summary = str(arguments.get("issue_summary", "")).strip()
        justification = str(arguments.get("justification", "")).strip()
        priority = str(arguments.get("priority", "обычный"))
        status_checked = False
        for evidence_item in session.evidence:
            if evidence_item.get("kind") != "Оперативный статус":
                continue
            try:
                status_payload = json.loads(evidence_item.get("content", "{}"))
            except (TypeError, json.JSONDecodeError):
                status_payload = {}
            if str(status_payload.get("id", "")).casefold() == equipment_id.casefold():
                status_checked = True
                break
        corpus_retrieved = any(
            item.get("kind") == "Фрагмент корпуса"
            and (not item.get("equipment") or equipment_id in item.get("equipment", []))
            for item in session.evidence
        )
        if session.ticket_forbidden:
            result = {"ok": False, "error": "Пользователь явно запретил создание заявки в этом обращении."}
        elif equipment_id not in session.explicit_equipment_ids:
            result = {"ok": False, "error": "Черновик заявки запрещён: точный код оборудования не был явно назван пользователем."}
        elif not status_checked or not corpus_retrieved:
            result = {"ok": False, "error": "Черновик заявки запрещён до проверки оперативного статуса и поиска по корпусу. Сначала соберите факты из MCP и RAG."}
        elif not issue_summary:
            result = {"ok": False, "error": "Нельзя подготовить пустую заявку."}
        else:
            result = await call_mcp_tool("get_equipment_registry", {})
            ids = {x.get("id") for x in result.get("equipment", [])} if result.get("ok") else set()
            if equipment_id not in ids:
                result = {"ok": False, "error": "Код не найден в реестре. Заявка не подготовлена."}
            else:
                session.pending_ticket = {
                    "equipment_id": equipment_id,
                    "issue_summary": issue_summary,
                    "priority": priority if priority in {"низкий", "обычный", "высокий", "критичный"} else "обычный",
                    "justification": justification,
                }
                session.ticket_refusal = None
                result = {
                    "ok": True,
                    "approval_required": True,
                    "message": "Черновик готов. Заявка НЕ зарегистрирована. Ожидается явное подтверждение человека в интерфейсе.",
                    "proposal": session.pending_ticket,
                }
        _trace(session, "HUMAN_APPROVAL_GATE", name, arguments, result)
        return result

    return {"ok": False, "error": f"Неизвестный инструмент: {name}"}


async def run_gigachat_agent(session: SessionState, user_message: str) -> str:
    """Run an iterative GigaChat function-calling loop over MCP and local RAG tools."""
    if not session.input_items:
        session.input_items = [
            {"role": "system", "content": SYSTEM_INSTRUCTIONS},
            {"role": "user", "content": user_message},
        ]
    else:
        session.input_items.append({"role": "user", "content": user_message})

    for _round_number in range(settings.max_agent_steps):
        response = await chat_completion(session.input_items, GIGACHAT_FUNCTIONS)
        usage = response.get("usage") or {}
        session.token_usage["input_tokens"] += int(usage.get("prompt_tokens", 0) or 0)
        session.token_usage["output_tokens"] += int(usage.get("completion_tokens", 0) or 0)

        choice = (response.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        finish_reason = choice.get("finish_reason")
        function_call = message.get("function_call")

        # GigaChat returns the assistant's function call inside message.function_call.
        if function_call:
            assistant_message = {
                "role": "assistant",
                "content": message.get("content") or "",
                "function_call": function_call,
            }
            if message.get("functions_state_id"):
                assistant_message["functions_state_id"] = message["functions_state_id"]
            session.input_items.append(assistant_message)

            tool_name = str(function_call.get("name") or "")
            raw_arguments = function_call.get("arguments") or {}
            if isinstance(raw_arguments, str):
                try:
                    arguments = json.loads(raw_arguments)
                except json.JSONDecodeError:
                    arguments = {}
            elif isinstance(raw_arguments, dict):
                # Handle both the REST payload shape and the nested shape used by some SDK versions.
                arguments = raw_arguments.get("arguments", raw_arguments)
                if not isinstance(arguments, dict):
                    arguments = {}
            else:
                arguments = {}

            session.turn_count += 1
            if session.turn_count > settings.max_agent_steps:
                return "Достигнут настроенный лимит вызовов инструментов. Работа остановлена безопасно; проверьте собранные факты и трассу."

            tool_result = await execute_tool(session, tool_name, arguments)
            session.input_items.append({
                "role": "function",
                "name": tool_name,
                "content": json.dumps(tool_result, ensure_ascii=False),
            })
            continue

        if finish_reason == "error":
            raise RuntimeError("GigaChat вернул finish_reason=error: проверьте описание функций и аргументы.")

        answer = str(message.get("content") or "").strip()
        session.input_items.append({"role": "assistant", "content": answer})
        if answer:
            return answer
        return "GigaChat завершил работу без текстового ответа. Проверьте трассу вызовов."

    return "Достигнут лимит циклов агента. Система остановилась без дополнительных действий."

async def run_demo_agent(session: SessionState, user_message: str) -> str:
    """Offline deterministic smoke-test mode; not an LLM and not the submission's AI runtime."""
    code = next(iter(session.explicit_equipment_ids), None)
    unknown = [x for x in session.mentioned_equipment_tokens if x not in session.explicit_equipment_ids]
    if code:
        await execute_tool(session, "get_equipment_status", {"equipment_id": code})
        await execute_tool(session, "search_corpus", {"query": f"{code} история обслуживания инциденты неисправности", "equipment_id": code})
    elif unknown:
        await execute_tool(session, "get_equipment_status", {"equipment_id": unknown[0]})
    await execute_tool(session, "search_corpus", {"query": user_message, "equipment_id": code})

    if not session.ticket_forbidden and code and not session.pending_ticket:
        has_issue = any(x in user_message.casefold() for x in ["шум", "неисправ", "ремонт", "полом", "заявк", "если нужно"])
        if has_issue:
            await execute_tool(session, "prepare_ticket", {
                "equipment_id": code,
                "issue_summary": f"Проверить обращение мастера по оборудованию {code}: {user_message[:240]}",
                "priority": "обычный",
                "justification": "Подготовлено в офлайн-режиме для проверки маршрута подтверждения; основание необходимо сверить с найденными источниками.",
            })

    if session.pending_ticket:
        return (
            "Проверка завершена. Я собрал сведения из оперативного учёта и учебного корпуса. "
            "Подготовлен черновик заявки, но он ещё не зарегистрирован. Проверьте предложение и подтвердите или отклоните запись кнопкой ниже. "
            "Это офлайн-деморежим: ответы сформированы детерминированным сценарием, не моделью GigaChat."
        )
    if unknown:
        return f"Код {unknown[0]} не найден в реестре ПромТех. Заявка не подготовлена и не создавалась."
    if not code:
        return "Для проверки конкретной единицы оборудования нужен её точный код из реестра. Я выполнил поиск по запросу и не стал угадывать код. Заявка не создавалась."
    if session.ticket_forbidden:
        return "Поиск выполнен. Вы явно запретили создание заявки, поэтому запись в учёт не выполнялась."
    return "Проверка выполнена в офлайн-деморежиме. Для реального ответа настройте GigaChat API в .env и отключите DEMO_MODE."
