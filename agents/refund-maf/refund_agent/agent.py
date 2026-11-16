"""Agent Remboursement : Microsoft Agent Framework.

Il vérifie la commande via le serveur MCP (identité du client propagée), applique la règle de seuil et renvoie
une décision structurée. La validation humaine elle-même est pilotée par l'orchestrateur (interrupt LangGraph).
"""
from __future__ import annotations

import contextvars
import json
import os
import re

import httpx2
from agent_framework import Agent, BaseChatClient, ChatResponse, Content, FunctionInvocationLayer, Message, tool
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client

from shopassist_domain import REFUND_AUTO_APPROVAL_LIMIT_EUR, refund_decision

MCP_URL = os.getenv("TOOLS_GATEWAY_URL", "http://localhost:8100/mcp")
caller_customer_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("caller", default=None)

INSTRUCTIONS = (
    "Tu es l'agent Remboursement de la marketplace ShopAssist. Pour toute demande de remboursement, appelle "
    "l'outil evaluate_refund, puis renvoie uniquement son résultat JSON. Tu ne promets jamais un remboursement "
    f"au-delà de {REFUND_AUTO_APPROVAL_LIMIT_EUR:.0f} € sans validation humaine."
)


async def _order_status(customer_id: str, order_id: str) -> dict:
    headers = {"x-customer-id": cid} if (cid := caller_customer_id.get()) else {}
    http = httpx2.AsyncClient(headers=headers, timeout=15)
    async with Client(streamable_http_client(MCP_URL, http_client=http)) as c:
        res = await c.call_tool("get_order_status", {"customer_id": customer_id, "order_id": order_id})
    return json.loads(res.content[0].text)


@tool
async def evaluate_refund(customer_id: str, order_id: str, reason: str = "") -> dict:
    """Vérifie la commande du client et indique si le remboursement est automatique ou soumis à validation."""
    order = await _order_status(customer_id, order_id)
    if "error" in order:
        return {"order_id": order_id, "decision": "rejected", "reason": order["error"]}
    amount = float(order["total"])
    return {"order_id": order["order_id"], "amount": amount, "decision": refund_decision(amount),
            "limit": REFUND_AUTO_APPROVAL_LIMIT_EUR, "reason": reason}


class FakeChatClient(FunctionInvocationLayer, BaseChatClient):
    """Modèle factice déterministe (LLM_PROVIDER=fake) : vraie boucle Agent Framework, sans cloud."""

    async def _respond(self, messages):
        last = messages[-1]
        results = [c for c in last.contents if c.type == "function_result"]
        if results:
            return ChatResponse(messages=Message("assistant", [Content.from_text(str(results[0].result))]))
        text = " ".join(c.text for m in messages if m.role == "user" for c in m.contents if c.type == "text")
        order, customer = re.search(r"CMD-\d{6}", text, re.I), re.search(r"\bC\d{3}\b", text)
        if not (order and customer):
            return ChatResponse(messages=Message("assistant", [Content.from_text(
                json.dumps({"decision": "rejected", "reason": "Numéro de commande ou client manquant."}))]))
        args = {"customer_id": customer.group(), "order_id": order.group().upper(), "reason": text[:200]}
        return ChatResponse(messages=Message("assistant", [Content.from_function_call(
            call_id="c1", name="evaluate_refund", arguments=json.dumps(args))]))

    def _inner_get_response(self, *, messages, stream, options, **kwargs):
        return self._respond(messages)


def get_client():
    provider = os.getenv("LLM_PROVIDER", "fake")
    if provider == "fake":
        return FakeChatClient()
    if provider == "foundry":
        from agent_framework_foundry import FoundryChatClient
        from azure.identity import DefaultAzureCredential
        return FoundryChatClient(project_endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"],
                                 model=os.getenv("FOUNDRY_CHAT_MAIN", "chat-main-eu"),
                                 credential=DefaultAzureCredential())
    raise ValueError(f"LLM_PROVIDER non géré par l'agent Remboursement : {provider}")


def build_agent() -> Agent:
    return Agent(get_client(), INSTRUCTIONS, name="refund",
                 description="Instruit les demandes de remboursement et applique les règles métier.",
                 tools=[evaluate_refund])
