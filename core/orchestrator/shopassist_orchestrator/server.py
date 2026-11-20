"""Serveur HTTP de l'orchestrateur, au contrat d'AgentCore Runtime (protocole HTTP : POST /invocations, GET /ping).

Le même conteneur sert de hosted agent Foundry et d'agent Agent Runtime (adaptateurs de chaque plateforme).
"""
from __future__ import annotations

import os
import uuid

from langgraph.types import Command
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from shopassist_domain import agentcore

from .graph import build_graph, initial_state, resume_without_checkpoint

GRAPH = build_graph()


def authenticated_customer(request: Request, body: dict) -> tuple[str | None, str | None]:
    """Jeton JWT du client (runtime en mode CUSTOM_JWT, module 5.1) et client qu'il désigne (claim customer_id).

    Le runtime a déjà vérifié le jeton (signature, émetteur, client autorisé) : on ne fait qu'en lire les claims.
    Le client du jeton l'emporte sur celui du corps de la requête. Sans jeton (SigV4, local) : celui du corps.
    """
    token = agentcore.bearer_of(request.headers.get("authorization"))
    claim = agentcore.jwt_claims(token).get("customer_id") if token else None
    return token, claim or body.get("customer_id")


def session_context(request: Request):
    """Module 5.4 : identifiant de session AgentCore -> attribut session.id des spans (baggage OpenTelemetry).

    Les évaluations regroupent les spans par session.id. Sans ADOT (local, tests), rien n'est fait.
    """
    sid = request.headers.get(agentcore.SESSION_HEADER)
    if not sid:
        return None
    try:
        from opentelemetry import baggage, context, trace
    except ImportError:
        return None
    trace.get_current_span().set_attribute("session.id", sid)
    return context.attach(baggage.set_baggage("session.id", sid))


async def invocations(request: Request) -> JSONResponse:
    body = await request.json()
    token, customer = authenticated_customer(request, body)
    if customer:
        body["customer_id"] = customer
    reset = agentcore.user_token.set(token)
    otel = session_context(request)
    try:
        return await _invoke(body)
    finally:
        agentcore.user_token.reset(reset)
        if otel is not None:
            from opentelemetry import context
            context.detach(otel)


async def _invoke(body: dict) -> JSONResponse:
    thread_id = body.get("thread_id") or f"t-{uuid.uuid4().hex[:12]}"
    cfg = {"configurable": {"thread_id": thread_id}}
    if body.get("question") == "__whoami__" and os.getenv("ALLOW_WHOAMI") == "true":
        from .whoami import report
        return JSONResponse({"thread_id": thread_id, "whoami": report()})
    if "resume" in body:
        if (await GRAPH.aget_state(cfg)).next:            # fil interrompu présent dans cette microVM
            out = await GRAPH.ainvoke(Command(resume=body["resume"]), cfg)
        elif body.get("pending"):                         # état perdu : reprise à partir de la demande renvoyée
            out = resume_without_checkpoint(body["pending"], body["resume"])
        else:
            return JSONResponse({"thread_id": thread_id, "error": "Aucune demande en attente pour ce fil."},
                                status_code=409)
    else:
        out = await GRAPH.ainvoke(initial_state(body["customer_id"], body["question"]), cfg)
    pending = out["__interrupt__"][0].value if "__interrupt__" in out else None
    return JSONResponse({"thread_id": thread_id, "intent": out.get("intent"), "answer": out.get("answer"),
                         "trace": out.get("trace", []), "pending_approval": pending})


async def ping(_: Request) -> JSONResponse:
    return JSONResponse({"status": "Healthy"})


app = Starlette(routes=[Route("/invocations", invocations, methods=["POST"]), Route("/ping", ping),
                        Route("/readiness", ping)])   # /readiness : contrôle de santé des hosted agents Foundry

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
