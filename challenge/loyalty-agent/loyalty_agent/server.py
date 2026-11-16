"""Serveur A2A 1.0 de l'agent Fidélité (a2a-sdk 1.3). L'identité du client arrive dans l'en-tête x-customer-id."""
from __future__ import annotations

import os

from a2a.helpers.proto_helpers import new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes.agent_card_routes import create_agent_card_routes
from a2a.server.routes.jsonrpc_routes import create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill, Role
from starlette.applications import Starlette

from .logic import handle

VERSION = "1.0.0"


class LoyaltyExecutor(AgentExecutor):
    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        text = context.get_user_input()
        customer = text.rsplit("(client ", 1)[-1].rstrip(")") if "(client " in text else "inconnu"
        await event_queue.enqueue_event(new_text_message(handle(text, customer), context_id=context.context_id,
                                                         task_id=context.task_id, role=Role.ROLE_AGENT))

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise NotImplementedError


def agent_card(url: str) -> AgentCard:
    return AgentCard(name="Agent Fidélité", description="Points de fidélité et gestes commerciaux plafonnés.",
                     version=VERSION,
                     supported_interfaces=[AgentInterface(url=url, protocol_binding="JSONRPC", protocol_version="1.0")],
                     capabilities=AgentCapabilities(streaming=False),
                     default_input_modes=["text"], default_output_modes=["text"],
                     skills=[AgentSkill(id="get_points", name="get_points", description="Solde de points", tags=["fidélité"]),
                             AgentSkill(id="grant_gesture", name="grant_gesture",
                                        description="Geste commercial plafonné à 20 €", tags=["fidélité"])])


def app(port: int | None = None):
    port = port or int(os.getenv("PORT", "9005"))
    card = agent_card(os.getenv("PUBLIC_URL", f"http://127.0.0.1:{port}/"))
    handler = DefaultRequestHandler(agent_executor=LoyaltyExecutor(), task_store=InMemoryTaskStore(), agent_card=card)
    return Starlette(routes=create_agent_card_routes(card) + create_jsonrpc_routes(handler, rpc_url="/"))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app(), host="0.0.0.0", port=int(os.getenv("PORT", "9005")))
