from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any


def approval_signature(confirmation_id: str, proposal: dict[str, Any], secret: str) -> str:
    """Sign a human-approved ticket payload for the private MCP write tool."""
    if not secret:
        raise ValueError("MCP_APPROVAL_SECRET is not configured")
    body = json.dumps(
        {"confirmation_id": confirmation_id, "proposal": proposal},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def verify_approval_signature(
    confirmation_id: str, proposal: dict[str, Any], secret: str, provided: str
) -> bool:
    if not secret or not provided:
        return False
    try:
        expected = approval_signature(confirmation_id, proposal, secret)
    except ValueError:
        return False
    return hmac.compare_digest(expected, provided)
