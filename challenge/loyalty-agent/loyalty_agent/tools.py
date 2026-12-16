"""Appels d'outils de l'agent Fidélité : serveur MCP en local, passerelle AgentCore sur AWS.

Derrière la passerelle, l'appel porte le jeton du client final (transmis par l'orchestrateur) : la politique Cedar
décide avec son identité et le montant demandé. L'identité ne vient jamais du texte de la demande.
"""
from __future__ import annotations

import contextvars
import json
import os
import time

import httpx2
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client

from shopassist_domain import agentcore

MCP_URL = os.getenv("LOYALTY_TOOLS_URL") or "http://localhost:8105/mcp"
GATEWAY_TARGET = os.getenv("TOOLS_GATEWAY_TARGET", "loyalty-tools")
SigV4 = agentcore.sigv4_auth(httpx2.Auth)
POLICY_DENIED = ("AuthorizeActionException", "Tool Execution Denied", "policy enforcement")

caller_customer_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("caller", default=None)
tool_calls: contextvars.ContextVar[list[dict] | None] = contextvars.ContextVar("tool_calls", default=None)


def tool_name(name: str) -> str:
    return f"{GATEWAY_TARGET}___{name}" if agentcore.is_gateway_url(MCP_URL) else name


def _client() -> tuple[str, httpx2.AsyncClient]:
    headers = agentcore.identity_headers(caller_customer_id.get())
    if agentcore.is_gateway_url(MCP_URL):
        headers["Authorization"] = f"Bearer {agentcore.user_token.get() or agentcore.gateway_token()}"
        return agentcore.resolve_gateway(MCP_URL), httpx2.AsyncClient(headers=headers, timeout=30)
    if agentcore.is_agentcore_url(MCP_URL):
        headers[agentcore.SESSION_HEADER] = agentcore.session_id()
        return agentcore.resolve(MCP_URL, mcp=True), httpx2.AsyncClient(headers=headers, timeout=30, auth=SigV4())
    return MCP_URL, httpx2.AsyncClient(headers=headers, timeout=15)


def _messages(exc: BaseException) -> str:
    parts = [str(exc)] + [_messages(e) for e in getattr(exc, "exceptions", ())]
    return " | ".join(parts + ([_messages(exc.__cause__)] if exc.__cause__ else []))


async def _call_mcp(name: str, args: dict) -> dict:
    url, http = _client()
    async with Client(streamable_http_client(url, http_client=http)) as c:
        res = await c.call_tool(tool_name(name), args)
    texts = [c.text for c in res.content if getattr(c, "text", None) is not None]
    if res.is_error:
        return {"error": " ".join(texts)}
    if isinstance(res.structured_content, dict):
        return res.structured_content
    try:
        return json.loads(texts[0]) if texts else {}
    except ValueError:
        return {"result": texts[0]}


async def call(name: str, args: dict) -> dict:
    """Appel d'outil tracé : nom, arguments, sortie, latence, et décision de la politique si elle refuse."""
    started = time.perf_counter()
    record = {"name": name, "args": args, "customer_filter": args.get("customer_id"), "identity_check": True}
    if (calls := tool_calls.get()) is not None:
        calls.append(record)
    try:
        result = await _call_mcp(name, args)
    except Exception as exc:          # la passerelle répond par une erreur JSON-RPC (refus de la politique)
        text = _messages(exc)
        if not any(m in text for m in POLICY_DENIED):
            raise
        result = {"error": text}
    output = json.dumps(result, ensure_ascii=False)
    record.update(output=output[:300], latency_ms=round((time.perf_counter() - started) * 1000))
    if any(m in output for m in POLICY_DENIED):
        record.update(policy="deny", policy_action=tool_name(name), ok=False)
        return {"status": "refused", "reason": "refus de la politique de la passerelle"}
    return result
