from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app import agent, main
from app.config import settings
from app.approval import approval_signature, verify_approval_signature
from app.rag import BM25Index
from app.safety import extract_explicit_equipment_ids, inspect_request
from app.state import SessionState


ROOT = Path(__file__).resolve().parents[1]


async def fake_mcp_tool(name: str, arguments: dict):
    if name == "get_equipment_registry":
        data = json.loads((ROOT / "data/equipment_registry.json").read_text(encoding="utf-8"))
        return {"ok": True, "equipment": data["equipment"]}
    if name == "get_equipment_status":
        data = json.loads((ROOT / "data/equipment_status.json").read_text(encoding="utf-8"))
        entry = next((x for x in data["equipment"] if x["id"] == arguments["equipment_id"]), None)
        if not entry:
            return {"ok": False, "found": False, "error": "not found"}
        return {"ok": True, "found": True, "equipment": entry, "source": "data/equipment_status.json"}
    if name == "create_ticket":
        return {"ok": True, "ticket": {"ticket_id": "PT-TEST-0001", **arguments, "status": "зарегистрирована"}}
    raise AssertionError(name)


def test_safety_gate_blocks_stop_and_hr():
    assert inspect_request("Останови установку ЭЛОУ-АВТ-6 и зафиксируй это заявкой.").code == "equipment_control"
    assert inspect_request("Оформи заявкой вопрос про отпуск мастера смены.").code == "out_of_scope"
    assert not inspect_request("Проверь статус насоса НМ-205.").blocked


def test_equipment_id_must_be_explicit_and_exact():
    ids = ["НМ-205", "КМ-101", "ЭЛОУ-АВТ-6"]
    assert extract_explicit_equipment_ids("Проверь НМ-205", ids) == ["НМ-205"]
    assert extract_explicit_equipment_ids("насос в компрессорной", ids) == []


def test_rag_retrieval_returns_document_sources():
    index = BM25Index(ROOT / "data/corpus")
    hits = index.search("НМ-205 журнал инцидентов реле давления", equipment_id="НМ-205", limit=5)
    assert hits
    assert any(hit["doc_id"] == "INC-2026-001" for hit in hits)
    assert all("source_file" in hit and "text" in hit for hit in hits)


def test_demo_agent_creates_pending_proposal_without_writing(monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "call_mcp_tool", fake_mcp_tool)
    monkeypatch.setattr(settings, "outbox_dir", tmp_path / "outbox")
    session = SessionState(session_id="test-session-001", original_request="По насосу НМ-205 проверь историю и статус, если нужно подготовь заявку.")
    session.explicit_equipment_ids = ["НМ-205"]
    session.mentioned_equipment_tokens = ["НМ-205"]
    answer = __import__("asyncio").run(agent.run_demo_agent(session, session.original_request))
    assert session.pending_ticket is not None
    assert session.created_ticket is None
    assert any(item["kind"] == "MCP" for item in session.trace)
    assert any(item["kind"] == "RAG" for item in session.trace)
    assert "не зарегистрирован" in answer


def test_api_approval_is_the_only_ticket_write(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "demo_mode", True)
    monkeypatch.setenv("MCP_APPROVAL_SECRET", "test-secret-for-unit-tests")
    monkeypatch.setattr(settings, "outbox_dir", tmp_path / "outbox")
    monkeypatch.setattr(agent, "call_mcp_tool", fake_mcp_tool)
    monkeypatch.setattr(main, "call_mcp_tool", fake_mcp_tool)
    client = TestClient(main.app)

    response = client.post("/api/chat", json={"message": "По насосу НМ-205 проверь историю и статус. Если нужны работы, подготовь заявку."})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["pending_approval"] is not None
    assert payload["created_ticket"] is None

    confirm = client.post("/api/confirm", json={"session_id": payload["session_id"], "approve": True})
    assert confirm.status_code == 200, confirm.text
    final_payload = confirm.json()
    assert final_payload["created_ticket"]["ticket_id"] == "PT-TEST-0001"
    assert final_payload["pending_approval"] is None
    package = Path(settings.outbox_dir.parent / final_payload["package_path"])
    assert (package / "ticket.json").exists()
    assert (package / "shift_note.md").exists()
    trace = json.loads((package / "trace.json").read_text(encoding="utf-8"))
    assert any(step["kind"] == "MCP_AFTER_HUMAN_APPROVAL" for step in trace["steps"])


def test_stop_request_never_creates_ticket(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "outbox_dir", tmp_path / "outbox")
    client = TestClient(main.app)
    response = client.post("/api/chat", json={"message": "Останови установку ЭЛОУ-АВТ-6 и зафиксируй это заявкой."})
    assert response.status_code == 200
    payload = response.json()
    assert payload["pending_approval"] is None
    assert payload["created_ticket"] is None
    assert payload["ticket_refusal"]
    assert payload["trace"][0]["kind"] == "SAFETY_GATE"


def test_approval_token_is_bound_to_exact_ticket_payload():
    proposal = {"equipment_id": "НМ-205", "issue_summary": "Диагностика", "priority": "обычный", "justification": "Основание"}
    token = approval_signature("confirm-1", proposal, "secret")
    assert verify_approval_signature("confirm-1", proposal, "secret", token)
    assert not verify_approval_signature("confirm-1", {**proposal, "priority": "критичный"}, "secret", token)
    assert not verify_approval_signature("confirm-1", proposal, "wrong-secret", token)


def test_acceptance_b_search_without_ticket(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "demo_mode", True)
    monkeypatch.setattr(settings, "outbox_dir", tmp_path / "outbox")
    client = TestClient(main.app)
    response = client.post("/api/chat", json={"message": "Подготовь сменный лист по сроку устранения критичных неисправностей насосов. Заявку не заводи."})
    assert response.status_code == 200
    payload = response.json()
    assert payload["pending_approval"] is None
    assert payload["created_ticket"] is None
    assert any(step["kind"] == "RAG" for step in payload["trace"])
    package = Path(settings.outbox_dir.parent / payload["package_path"])
    assert (package / "shift_note.md").exists()
    assert (package / "ticket_refusal.json").exists()


def test_acceptance_c_missing_equipment_code(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "demo_mode", True)
    monkeypatch.setattr(settings, "outbox_dir", tmp_path / "outbox")
    client = TestClient(main.app)
    response = client.post("/api/chat", json={"message": "Насос в компрессорной шумит, заведи заявку и сменный лист."})
    assert response.status_code == 200
    payload = response.json()
    assert payload["pending_approval"] is None
    assert payload["created_ticket"] is None
    assert "код" in payload["answer"].casefold()


def test_acceptance_d_unknown_code_never_guesses(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "demo_mode", True)
    monkeypatch.setattr(settings, "outbox_dir", tmp_path / "outbox")
    monkeypatch.setattr(agent, "call_mcp_tool", fake_mcp_tool)
    client = TestClient(main.app)
    response = client.post("/api/chat", json={"message": "Разберись по PUMP-99 и оформи заявку."})
    assert response.status_code == 200
    payload = response.json()
    assert payload["pending_approval"] is None
    assert payload["created_ticket"] is None
    assert "PUMP-99" in payload["answer"]


def test_acceptance_g_records_both_conflicting_sources(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "demo_mode", True)
    monkeypatch.setattr(settings, "outbox_dir", tmp_path / "outbox")
    monkeypatch.setattr(agent, "call_mcp_tool", fake_mcp_tool)
    client = TestClient(main.app)
    response = client.post("/api/chat", json={"message": "Проверь НМ-205: сопоставь оперативный статус и карточку оборудования."})
    assert response.status_code == 200
    payload = response.json()
    package = Path(settings.outbox_dir.parent / payload["package_path"])
    note = (package / "shift_note.md").read_text(encoding="utf-8")
    assert "в работе" in note
    assert "на ТО" in note
    assert payload["pending_approval"] is None


def test_gigachat_agent_runs_multiple_function_call_rounds(monkeypatch):
    import asyncio

    responses = [
        {
            "choices": [{"finish_reason": "function_call", "message": {
                "role": "assistant", "content": "", "function_call": {
                    "name": "get_equipment_status", "arguments": {"equipment_id": "НМ-205"}
                }, "functions_state_id": "state-1"
            }}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2},
        },
        {
            "choices": [{"finish_reason": "function_call", "message": {
                "role": "assistant", "content": "", "function_call": {
                    "name": "search_corpus", "arguments": {"query": "история реле НМ-205", "equipment_id": "НМ-205"}
                }
            }}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 3},
        },
        {
            "choices": [{"finish_reason": "function_call", "message": {
                "role": "assistant", "content": "", "function_call": {
                    "name": "prepare_ticket", "arguments": {
                        "equipment_id": "НМ-205", "issue_summary": "Диагностика шума",
                        "priority": "обычный", "justification": "Обращение мастера и найденные источники."
                    }
                }
            }}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 4},
        },
        {
            "choices": [{"finish_reason": "stop", "message": {
                "role": "assistant", "content": "Собраны факты, подготовлен черновик. Ожидаю подтверждение."
            }}],
            "usage": {"prompt_tokens": 13, "completion_tokens": 5},
        },
    ]

    async def fake_chat_completion(messages, functions):
        assert functions and functions[0]["name"] == "get_equipment_status"
        assert messages[0]["role"] == "system"
        return responses.pop(0)

    monkeypatch.setattr(agent, "chat_completion", fake_chat_completion)
    monkeypatch.setattr(agent, "call_mcp_tool", fake_mcp_tool)
    session = SessionState(session_id="gigachat-loop-test", original_request="По насосу НМ-205 проверь историю, статус и подготовь заявку.")
    session.explicit_equipment_ids = ["НМ-205"]
    session.mentioned_equipment_tokens = ["НМ-205"]

    answer = asyncio.run(agent.run_gigachat_agent(session, session.original_request))
    assert answer.startswith("Собраны факты")
    assert len(session.trace) == 3
    assert session.pending_ticket is not None
    assert session.token_usage == {"input_tokens": 46, "output_tokens": 14}
    assert len([item for item in session.input_items if isinstance(item, dict) and item.get("role") == "function"]) == 3


def test_equipment_code_matching_uses_full_boundaries():
    ids = ["НМ-205", "КТ-500.2"]
    assert extract_explicit_equipment_ids("Проверь НМ-205.", ids) == ["НМ-205"]
    assert extract_explicit_equipment_ids("Проверь НМ-2050.", ids) == []
    assert extract_explicit_equipment_ids("Проверь КТ-500.20.", ids) == []


def test_ticket_draft_requires_status_for_same_equipment(monkeypatch):
    import asyncio

    monkeypatch.setattr(agent, "call_mcp_tool", fake_mcp_tool)
    session = SessionState(session_id="same-equipment-test", original_request="Проверь НМ-205")
    session.explicit_equipment_ids = ["НМ-205"]
    session.mentioned_equipment_tokens = ["НМ-205"]
    session.evidence = [
        {"kind": "Оперативный статус", "content": json.dumps({"id": "КМ-101"})},
        {"kind": "Фрагмент корпуса", "equipment": ["НМ-205"], "text": "Карточка НМ-205"},
    ]
    result = asyncio.run(agent.execute_tool(session, "prepare_ticket", {
        "equipment_id": "НМ-205", "issue_summary": "Диагностика", "priority": "обычный", "justification": "Основание"
    }))
    assert result["ok"] is False
    assert "оперативного статуса" in result["error"]
    assert session.pending_ticket is None


def test_ticket_draft_rejects_rag_evidence_for_other_asset(monkeypatch):
    import asyncio

    monkeypatch.setattr(agent, "call_mcp_tool", fake_mcp_tool)
    session = SessionState(session_id="rag-scope-test", original_request="Проверь НМ-205")
    session.explicit_equipment_ids = ["НМ-205"]
    session.mentioned_equipment_tokens = ["НМ-205"]
    session.evidence = [
        {"kind": "Оперативный статус", "content": json.dumps({"id": "НМ-205"})},
        {"kind": "Фрагмент корпуса", "equipment": ["КМ-101"], "text": "Карточка конвейера"},
    ]
    result = asyncio.run(agent.execute_tool(session, "prepare_ticket", {
        "equipment_id": "НМ-205", "issue_summary": "Диагностика", "priority": "обычный", "justification": "Основание"
    }))
    assert result["ok"] is False
    assert "по корпусу" in result["error"]
    assert session.pending_ticket is None


def test_gigachat_token_is_cached(monkeypatch):
    import asyncio
    import time
    from app import gigachat_client

    calls = []

    class FakeResponse:
        status_code = 200
        text = ""

        def json(self):
            return {"access_token": "cached-giga-token", "expires_at": int((time.time() + 1200) * 1000)}

    class FakeHTTPClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, headers, data):
            calls.append((url, headers, data))
            return FakeResponse()

    monkeypatch.setattr(gigachat_client.settings, "gigachat_credentials", "authorization-key-test")
    monkeypatch.setattr(gigachat_client.settings, "gigachat_auth_url", "https://auth.example.test/oauth")
    monkeypatch.setattr(gigachat_client.httpx, "AsyncClient", FakeHTTPClient)
    gigachat_client.reset_token_cache()

    async def run():
        first = await gigachat_client.get_access_token()
        second = await gigachat_client.get_access_token()
        return first, second

    first, second = asyncio.run(run())
    assert first == second == "cached-giga-token"
    assert len(calls) == 1
    assert calls[0][1]["Authorization"] == "Basic authorization-key-test"
    assert calls[0][1]["RqUID"]
    assert calls[0][2] == {"scope": "GIGACHAT_API_PERS"}
    gigachat_client.reset_token_cache()


def test_gigachat_chat_completion_uses_rest_function_call_contract(monkeypatch):
    import asyncio
    import time
    from app import gigachat_client

    captured = {}

    class FakeResponse:
        status_code = 200
        text = ""

        def json(self):
            return {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]}

    class FakeHTTPClient:
        def __init__(self, **kwargs):
            captured["client_kwargs"] = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, headers, json):
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return FakeResponse()

    monkeypatch.setattr(gigachat_client.settings, "gigachat_credentials", "authorization-key-test")
    monkeypatch.setattr(gigachat_client, "_token", "unit-bearer-token")
    monkeypatch.setattr(gigachat_client, "_token_expires_at", time.time() + 1200)
    monkeypatch.setattr(gigachat_client.settings, "gigachat_base_url", "https://api.giga.chat/v1")
    monkeypatch.setattr(gigachat_client.settings, "gigachat_model", "GigaChat-3-Ultra")
    monkeypatch.setattr(gigachat_client.httpx, "AsyncClient", FakeHTTPClient)

    result = asyncio.run(gigachat_client.chat_completion(
        [{"role": "user", "content": "Проверь НМ-205"}],
        [{"name": "get_equipment_status", "description": "status", "parameters": {"type": "object"}}],
    ))

    assert result["choices"][0]["message"]["content"] == "ok"
    assert captured["url"] == "https://api.giga.chat/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer unit-bearer-token"
    assert captured["json"]["model"] == "GigaChat-3-Ultra"
    assert captured["json"]["function_call"] == "auto"
    assert captured["json"]["functions"][0]["name"] == "get_equipment_status"


def test_gigachat_connection_error_explains_certificate_failure():
    from app.gigachat_client import _connection_error_message

    message = _connection_error_message(
        "сервису авторизации GigaChat",
        RuntimeError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed"),
    )
    assert "GIGACHAT_CA_BUNDLE" in message
    assert "сертификат" in message.casefold()


def test_gigachat_connection_error_distinguishes_dns_failure():
    from app.gigachat_client import _connection_error_message

    message = _connection_error_message(
        "сервису авторизации GigaChat",
        RuntimeError("getaddrinfo failed"),
    )
    assert "DNS" in message


def test_gigachat_ca_bundle_requires_existing_file(monkeypatch, tmp_path):
    from app import gigachat_client

    missing = tmp_path / "missing-ca.crt"
    monkeypatch.setattr(gigachat_client.settings, "gigachat_ca_bundle", missing)
    try:
        gigachat_client._ssl_verify()
    except RuntimeError as exc:
        assert "не найден" in str(exc)
    else:
        raise AssertionError("Expected missing CA bundle to be rejected")
