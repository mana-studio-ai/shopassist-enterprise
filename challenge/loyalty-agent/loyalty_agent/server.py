"""Agent Fidélité (défi final) : serveur A2A 1.0 (a2a-sdk 1.3), ou serveur MCP de ses outils (LOYALTY_MODE=mcp).

L'agent est déterministe : il ne demande jamais un geste au-delà du plafond, il renvoie la demande en validation
humaine. Le client vient de l'en-tête d'identité de l'appel A2A (x-customer-id, ou l'en-tête préfixé d'AgentCore),
jamais du texte. La réponse joint un bloc de données : outils appelés et décision, lus par l'orchestrateur.
"""
from __future__ import annotations

import os

from a2a.helpers.proto_helpers import new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes.agent_card_routes import create_agent_card_routes
from a2a.server.routes.jsonrpc_routes import create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill, Part, Role
from google.protobuf.struct_pb2 import Struct, Value
from starlette.applications import Starlette

from shopassist_domain.agentcore import (A2AVersionMiddleware, PingMiddleware, customer_from_headers, user_token,
                                        user_token_from_headers)

from . import logic, tools

VERSION = "1.0.0"


async def answer(text: str, customer_id: str | None) -> tuple[str, dict]:
    """Réponse au client et décision : solde de points, geste accordé, ou validation humaine."""
    if not customer_id:
        return "Je ne peux pas identifier votre compte.", {"decision": "rejected", "reason": "client inconnu"}
    amount = logic.requested_amount(text)
    if amount is None:
        p = await tools.call("get_points", {"customer_id": customer_id})
        if "points" not in p:
            return "Je ne peux pas consulter vos points pour le moment.", {"decision": "error"}
        return f"Vous avez {p['points']} points de fidélité.", {"decision": "points", "points": p["points"]}
    decision = logic.gesture_decision(amount)
    if decision["decision"] == "needs_approval":
        return (f"Un geste de {amount:.2f} € dépasse le plafond de {decision['limit']:.0f} € : "
                "un conseiller doit valider."), decision
    if decision["decision"] == "rejected":
        return "Je ne peux pas accorder ce geste.", decision
    r = await tools.call("grant_gesture", {"customer_id": customer_id, "amount": int(amount)})
    if r.get("status") == "granted":
        return (f"Geste commercial de {amount:.2f} € accordé, sous forme de bon d'achat sur votre compte."),\
            {"decision": "granted", "amount": amount}
    return "Je ne peux pas accorder ce geste. Un conseiller peut vous aider.", \
        {"decision": "refused", "amount": amount, "reason": r.get("reason") or r.get("error", "")}


class LoyaltyExecutor(AgentExecutor):
    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        text, decision = await answer(context.get_user_input(), tools.caller_customer_id.get())
        message = new_text_message(text, context_id=context.context_id, task_id=context.task_id, role=Role.ROLE_AGENT)
        data = Struct()
        data.update({"tool_calls": tools.tool_calls.get() or [], "decision": decision, "model": "aucun (déterministe)"})
        message.parts.append(Part(data=Value(struct_value=data)))
        await event_queue.enqueue_event(message)

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise NotImplementedError


def agent_card(url: str) -> AgentCard:
    return AgentCard(name="Agent Fidélité", description="Points de fidélité et gestes commerciaux plafonnés à 20 €.",
                     version=VERSION,
                     supported_interfaces=[AgentInterface(url=url, protocol_binding="JSONRPC", protocol_version="1.0")],
                     capabilities=AgentCapabilities(streaming=False),
                     default_input_modes=["text"], default_output_modes=["text"],
                     skills=[AgentSkill(id="get_points", name="get_points", description="Solde de points",
                                        tags=["fidélité"]),
                             AgentSkill(id="grant_gesture", name="grant_gesture",
                                        description="Geste commercial plafonné à 20 €, validation humaine au-delà",
                                        tags=["fidélité"])])


class IdentityMiddleware:
    """Client authentifié et jeton du client final de l'appel A2A, copiés dans le contexte de la requête."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        a = tools.caller_customer_id.set(customer_from_headers(headers))
        b = user_token.set(user_token_from_headers(headers))
        c = tools.tool_calls.set([])
        try:
            return await self.app(scope, receive, send)
        finally:
            tools.tool_calls.reset(c)
            user_token.reset(b)
            tools.caller_customer_id.reset(a)


def app(port: int | None = None):
    port = port or int(os.getenv("PORT", "9005"))
    card = agent_card(os.getenv("PUBLIC_URL", f"http://127.0.0.1:{port}/"))
    handler = DefaultRequestHandler(agent_executor=LoyaltyExecutor(), task_store=InMemoryTaskStore(), agent_card=card)
    routes = create_agent_card_routes(card) + create_jsonrpc_routes(handler, rpc_url="/", enable_v0_3_compat=True)
    return PingMiddleware(A2AVersionMiddleware(IdentityMiddleware(Starlette(routes=routes))))


if __name__ == "__main__":
    import uvicorn
    if os.getenv("LOYALTY_MODE") == "mcp":            # même image, deuxième runtime : le serveur d'outils
        from .mcp_server import app as mcp_app
        uvicorn.run(mcp_app(), host="0.0.0.0", port=int(os.getenv("PORT", "8105")))
    else:
        uvicorn.run(app(), host="0.0.0.0", port=int(os.getenv("PORT", "9005")))
