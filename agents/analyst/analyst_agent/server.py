"""Serveur A2A 1.0 de l'agent Analyste (a2a-sdk 1.3, exécuteur écrit à la main autour du graphe LangGraph)."""
from __future__ import annotations

import os

from a2a.helpers.proto_helpers import new_data_part, new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes.agent_card_routes import create_agent_card_routes
from a2a.server.routes.jsonrpc_routes import create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill, Role
from starlette.applications import Starlette

from shopassist_domain.agentcore import A2AVersionMiddleware, PingMiddleware

from .agent import build_graph

VERSION = "1.0.0"


class AnalystExecutor(AgentExecutor):
    def __init__(self):
        self.graph = build_graph()

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        out = await self.graph.ainvoke({"request": context.get_user_input()})
        message = new_text_message(out["report"], context_id=context.context_id, task_id=context.task_id,
                                   role=Role.ROLE_AGENT)
        r = out.get("result") or {}
        # Données jointes (lues par l'orchestrateur et par make aws-ask) : étape d'exécution et graphique éventuel.
        step = "code_interpreter.execute" if r.get("backend") == "agentcore" else "sandbox.execute"
        data = {"steps": [{"step": step, "ok": bool(r.get("ok")), "duration_ms": r.get("duration_ms")}]}
        if r.get("chart_png_base64"):
            data["chart_png_base64"] = r["chart_png_base64"]
        message.parts.append(new_data_part(data))
        await event_queue.enqueue_event(message)

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        raise NotImplementedError("Annulation non prise en charge")


def agent_card(public_url: str) -> AgentCard:
    return AgentCard(
        name="Agent Analyste",
        description="Produit des rapports d'opérations en exécutant du code dans un bac à sable isolé.",
        version=VERSION,
        supported_interfaces=[AgentInterface(url=public_url, protocol_binding="JSONRPC", protocol_version="1.0")],
        capabilities=AgentCapabilities(streaming=False),
        default_input_modes=["text"], default_output_modes=["text"],
        skills=[AgentSkill(id="ops_report", name="ops_report",
                           description="Rapports sur les retards de livraison et les ventes par produit.",
                           tags=["rapport", "analyse"])],
    )


def app(port: int | None = None):
    port = port or int(os.getenv("PORT", "9004"))
    card = agent_card(os.getenv("PUBLIC_URL", f"http://127.0.0.1:{port}/"))
    handler = DefaultRequestHandler(agent_executor=AnalystExecutor(), task_store=InMemoryTaskStore(),
                                    agent_card=card)
    return PingMiddleware(A2AVersionMiddleware(
        Starlette(routes=create_agent_card_routes(card) + create_jsonrpc_routes(handler, rpc_url="/", enable_v0_3_compat=True))))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app(), host="0.0.0.0", port=int(os.getenv("PORT", "9004")))
