"""Agent Remboursement : Microsoft Agent Framework.

Il vérifie la commande via le serveur MCP (identité du client propagée), applique la règle de seuil et renvoie
une décision structurée. La validation humaine elle-même est pilotée par l'orchestrateur (interrupt LangGraph).
"""
from __future__ import annotations

import contextvars
import json
import os
from pathlib import Path
import re
import time

import httpx2
from agent_framework import Agent, BaseChatClient, ChatResponse, Content, FunctionInvocationLayer, Message, tool
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client

from shopassist_domain import REFUND_AUTO_APPROVAL_LIMIT_EUR, agentcore, foundry, refund_decision

# En local : http://localhost:8100/mcp. Sur AgentCore : agentcore://mcp_orders (résolu au premier appel, signé SigV4).
MCP_URL = os.getenv("TOOLS_GATEWAY_URL") or "http://localhost:8100/mcp"   # vide (azure.yaml avant la toolbox) = local
SigV4 = agentcore.sigv4_auth(httpx2.Auth)
caller_customer_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("caller", default=None)
# Appels d'outils de la requête A2A en cours, renvoyés à l'orchestrateur pour la trace (panneau Traces).
tool_calls: contextvars.ContextVar[list[dict] | None] = contextvars.ContextVar("tool_calls", default=None)

PROMPT_FILE = Path(__file__).parents[1] / "prompts" / "refund.md"   # versionné, empreinte dans agent.manifest.yaml
INSTRUCTIONS = PROMPT_FILE.read_text().strip().format(limit=f"{REFUND_AUTO_APPROVAL_LIMIT_EUR:.0f}")


def mcp_client() -> tuple[str, httpx2.AsyncClient]:
    """URL du serveur MCP et client HTTP : identité du client propagée, et sur AgentCore signature et session."""
    headers = agentcore.identity_headers(caller_customer_id.get())
    if foundry.is_toolbox_url(MCP_URL):        # Foundry 6.5 : toolbox du projet, jeton Entra de l'identité de l'agent
        return MCP_URL, httpx2.AsyncClient(headers=headers, timeout=30,
                                          auth=foundry.entra_auth(httpx2.Auth, foundry.AI_SCOPE)())
    if agentcore.is_agentcore_url(MCP_URL):
        headers[agentcore.SESSION_HEADER] = agentcore.session_id()
        return agentcore.resolve(MCP_URL, mcp=True), httpx2.AsyncClient(headers=headers, timeout=30, auth=SigV4())
    return MCP_URL, httpx2.AsyncClient(headers=headers, timeout=15)


async def _order_status(customer_id: str, order_id: str) -> dict:
    args = {"customer_id": customer_id, "order_id": order_id}
    if foundry.is_toolbox_url(MCP_URL) and (refusal := foundry.caller_check(args, caller_customer_id.get())):
        return {"error": refusal}            # le serveur MCP fait confiance à la toolbox : l'agent vérifie le client
    url, http = mcp_client()
    async with Client(streamable_http_client(url, http_client=http)) as c:
        name = "get_order_status"
        if foundry.is_toolbox_url(MCP_URL):
            name = foundry.toolbox_tool([t.name for t in (await c.list_tools()).tools], name)
        res = await c.call_tool(name, args)
    return json.loads(res.content[0].text)


@tool
async def evaluate_refund(customer_id: str, order_id: str, reason: str = "") -> dict:
    """Vérifie la commande du client et indique si le remboursement est automatique ou soumis à validation."""
    started = time.perf_counter()
    order = await _order_status(customer_id, order_id)
    if "error" in order:
        result = {"order_id": order_id, "decision": "rejected", "reason": order["error"]}
    else:
        amount = float(order["total"])
        result = {"order_id": order["order_id"], "amount": amount, "decision": refund_decision(amount),
                  "limit": REFUND_AUTO_APPROVAL_LIMIT_EUR, "reason": reason}
    if (calls := tool_calls.get()) is not None:
        calls.append({"name": "evaluate_refund", "args": {"customer_id": customer_id, "order_id": order_id,
                                                          "reason": reason},
                      "output": json.dumps(result, ensure_ascii=False), "customer_filter": customer_id,
                      "latency_ms": round((time.perf_counter() - started) * 1000)})
    return result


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


def model_id() -> str:
    provider = os.getenv("LLM_PROVIDER", "fake")
    if provider == "bedrock":
        return os.getenv("BEDROCK_MODEL_MAIN", "eu.amazon.nova-2-lite-v1:0")
    if provider == "foundry":
        return os.getenv("FOUNDRY_CHAT_MAIN", "chat-main-eu")
    if provider == "gemini":
        return os.getenv("GEMINI_MODEL_MAIN", "gemini-4-carbon")
    return "fake-refund"


def get_client():
    provider = os.getenv("LLM_PROVIDER", "fake")
    if provider == "fake":
        return FakeChatClient()
    if provider == "bedrock":
        import boto3
        from agent_framework_bedrock import BedrockChatClient
        return BedrockChatClient(model=model_id(), region=os.getenv("AWS_REGION", "eu-central-1"),
                                 boto3_session=boto3.Session(profile_name=os.getenv("AWS_PROFILE") or None))
    if provider == "foundry":
        from agent_framework_foundry import FoundryChatClient
        from azure.identity import DefaultAzureCredential
        return FoundryChatClient(project_endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"],
                                 model=os.getenv("FOUNDRY_CHAT_MAIN", "chat-main-eu"),
                                 credential=DefaultAzureCredential())
    if provider == "gemini":
        # Module 8 : Gemini par l'API compatible OpenAI d'Agent Platform (jeton du compte de service, renouvelé).
        # agent-framework-openai 1.18 : OpenAIChatClient vise l'API Responses ; Gemini expose Chat Completions.
        from agent_framework.openai import OpenAIChatCompletionClient
        from openai import AsyncOpenAI
        from shopassist_domain import gemini
        client = AsyncOpenAI(base_url=gemini.openai_base_url(), api_key=gemini.async_token,
                             http_client=gemini.openai_http_client())
        return OpenAIChatCompletionClient(model=gemini.openai_model("main"), async_client=client)
    raise ValueError(f"LLM_PROVIDER non géré par l'agent Remboursement : {provider}")


def build_agent() -> Agent:
    # Garde-fou du module 4.6 sur chaque appel Converse (Bedrock uniquement), si GUARDRAIL_ID est défini.
    guard = agentcore.guardrail_config() if os.getenv("LLM_PROVIDER", "fake") == "bedrock" else None
    return Agent(get_client(), INSTRUCTIONS, name="refund",
                 description="Instruit les demandes de remboursement et applique les règles métier.",
                 tools=[evaluate_refund], default_options={"guardrailConfig": guard} if guard else None)
