from __future__ import annotations

import json
from typing import Any

from app.config import settings


def _coerce_tool_result(result: Any) -> dict[str, Any]:
    structured = getattr(result, "structured_content", None)
    if structured is None:
        structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict):
        return structured
    content = getattr(result, "content", None) or []
    for item in content:
        text = getattr(item, "text", None)
        if text:
            try:
                value = json.loads(text)
                if isinstance(value, dict):
                    return value
            except json.JSONDecodeError:
                return {"ok": False, "error": text}
    return {"ok": False, "error": "MCP вернул пустой или неизвестный формат результата."}


async def call_mcp_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Call one tool on the standalone official MCP Streamable HTTP server."""
    try:
        from mcp import Client
    except ImportError as exc:
        raise RuntimeError("MCP SDK не установлен. Выполните ./start.sh для установки зависимостей.") from exc

    async with Client(settings.mcp_url) as client:
        result = await client.call_tool(name, arguments)
        return _coerce_tool_result(result)


async def list_mcp_tools() -> list[dict[str, Any]]:
    try:
        from mcp import Client
    except ImportError as exc:
        raise RuntimeError("MCP SDK не установлен.") from exc
    async with Client(settings.mcp_url) as client:
        result = await client.list_tools()
        tools = getattr(result, "tools", result)
        return [
            {
                "name": getattr(tool, "name", ""),
                "description": getattr(tool, "description", ""),
                "input_schema": getattr(tool, "input_schema", {}) or getattr(tool, "inputSchema", {}),
            }
            for tool in tools
        ]
