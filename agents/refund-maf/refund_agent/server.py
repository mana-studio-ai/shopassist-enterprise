"""Serveur A2A 1.0 de l'agent Remboursement (a2a-sdk 1.3 + A2AExecutor d'Agent Framework)."""
from __future__ import annotations

import os

from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes.agent_card_routes import create_agent_card_routes
from a2a.server.routes.jsonrpc_routes import create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, TaskState, AgentCard, AgentInterface, AgentSkill
from agent_framework_a2a import A2AExecutor
from starlette.applications import Starlette

from shopassist_domain.agentcore import A2AVersionMiddleware, PingMiddleware, customer_from_headers

from .agent import build_agent, caller_customer_id, model_id, tool_calls

VERSION = "1.0.3"


def agent_card(public_url: str) -> AgentCard:
    return AgentCard(
        name="Agent Remboursement",
        description="Instruit les demandes de remboursement et applique les règles métier (seuil, validation humaine).",
        version=VERSION,
        supported_interfaces=[AgentInterface(url=public_url, protocol_binding="JSONRPC", protocol_version="1.0")],
        capabilities=AgentCapabilities(streaming=False),
        default_input_modes=["text"], default_output_modes=["text"],
        skills=[AgentSkill(id="evaluate_refund", name="evaluate_refund",
                           description="Évalue une demande de remboursement et indique si une validation est requise.",
                           tags=["remboursement"])],
    )


class TracingA2AExecutor(A2AExecutor):
    """Publie dans les métadonnées de la tâche (`shopassist_trace`) les outils appelés, les tokens et le modèle.

    Agent Framework ne transmet en A2A que la réponse finale : les appels d'outils seraient sinon invisibles.
    Les métadonnées ne changent pas la réponse lue par un client A2A ordinaire.
    """

    async def _run(self, query, session, updater, run_kwargs=None) -> None:
        response = await self._agent.run(
            query, session=session, stream=False, **(self._run_kwargs if run_kwargs is None else run_kwargs))
        messages = response.messages if isinstance(response.messages, list) else [response.messages]
        for message in messages:
            await self.handle_events(message, updater)
        usage = response.usage_details or {}
        data = {"tool_calls": tool_calls.get() or [], "model": model_id(),
                "usage": {"inputTokens": usage.get("input_token_count") or 0,
                          "outputTokens": usage.get("output_token_count") or 0}}
        await updater.update_status(state=TaskState.TASK_STATE_WORKING, metadata={"shopassist_trace": data})


class IdentityMiddleware:
    """Copie le client authentifié de l'appel A2A (x-customer-id, ou l'en-tête préfixé d'AgentCore) dans le contexte."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        token = caller_customer_id.set(customer_from_headers(dict(scope.get("headers") or [])))
        calls = tool_calls.set([])
        try:
            return await self.app(scope, receive, send)
        finally:
            tool_calls.reset(calls)
            caller_customer_id.reset(token)


def app(port: int | None = None):
    port = port or int(os.getenv("PORT", "9003"))
    card = agent_card(os.getenv("PUBLIC_URL", f"http://127.0.0.1:{port}/"))
    handler = DefaultRequestHandler(agent_executor=TracingA2AExecutor(build_agent()),
                                    task_store=InMemoryTaskStore(), agent_card=card)
    # A2A 1.0 et 0.3 sur le même point d'accès : azd ai agent invoke et la passerelle Foundry envoient du 0.3
    routes = create_agent_card_routes(card) + create_jsonrpc_routes(handler, rpc_url="/", enable_v0_3_compat=True)
    return PingMiddleware(A2AVersionMiddleware(IdentityMiddleware(Starlette(routes=routes))))


if __name__ == "__main__":
    import uvicorn
    from shopassist_domain.foundry import start_embedded_mcp
    start_embedded_mcp()      # Foundry, module 6.4 : serveur MCP Commandes dans le conteneur (EMBEDDED_MCP=true)
    uvicorn.run(app(), host="0.0.0.0", port=int(os.getenv("PORT", "9003")))
