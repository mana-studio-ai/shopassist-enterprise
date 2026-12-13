"""Serveur HTTP de l'orchestrateur, au contrat d'AgentCore Runtime (protocole HTTP : POST /invocations, GET /ping).

Le même conteneur sert de hosted agent Foundry et d'agent Agent Runtime (adaptateurs de chaque plateforme).
"""
from __future__ import annotations

import json
import os
import uuid

from langgraph.types import Command
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from shopassist_domain import agentcore

from .graph import DISABLED_AGENTS, build_graph, initial_state, resume_without_checkpoint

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


def foundry_tracer():
    """7.4 : traces du graphe LangGraph vers Application Insights (hosted agent Foundry, onglet Traces).

    Spans OpenTelemetry au format gen_ai (invoke_agent, chat, execute_tool) émis par langchain-azure-ai. Actif seulement
    sur Azure, avec APPLICATIONINSIGHTS_CONNECTION_STRING (make azure-tracing) et l'extra « azure » installé.
    """
    conn = os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING")
    if not conn or os.getenv("CLOUD") != "azure":
        return None
    try:
        from langchain_azure_ai.callbacks.tracers import AzureAIOpenTelemetryTracer
    except ImportError:
        return None
    return AzureAIOpenTelemetryTracer(connection_string=conn, enable_content_recording=True, name="orchestrator",
                                      agent_id="orchestrator", provider_name="azure.ai.openai",
                                      trace_all_langgraph_nodes=True)


TRACER = foundry_tracer()
CUSTOMER_HEADER = "x-client-customer-id"   # hosted agents Foundry : seuls les en-têtes x-client-* traversent la passerelle


async def read_body(request: Request) -> dict:
    """Corps JSON ({"customer_id", "question"} ou {"resume"…}), ou texte brut (azd ai agent invoke, playground Foundry).

    En texte brut, le texte est la question et le client vient de l'en-tête x-client-customer-id.
    """
    raw = (await request.body()).decode("utf-8", "replace").strip()
    try:
        body = json.loads(raw) if raw else {}
    except ValueError:
        body = None
    if not isinstance(body, dict):
        body = {"question": raw}
    if request.headers.get(CUSTOMER_HEADER) and not body.get("customer_id"):
        body["customer_id"] = request.headers[CUSTOMER_HEADER]
    return body


async def invocations(request: Request) -> JSONResponse:
    body = await read_body(request)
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
    if TRACER is not None:
        cfg |= {"callbacks": [TRACER], "metadata": {"thread_id": thread_id, "customer_id": body.get("customer_id")}}
    if body.get("question") == "__whoami__" and os.getenv("ALLOW_WHOAMI") == "true":
        from .whoami import report
        return JSONResponse({"thread_id": thread_id, "whoami": report()})
    DISABLED_AGENTS.set(frozenset(body.get("disabled_agents") or []))   # bouton d'arrêt transmis par l'API
    if "resume" in body:
        if (await GRAPH.aget_state(cfg)).next:            # fil interrompu présent dans cette microVM
            out = await GRAPH.ainvoke(Command(resume=body["resume"]), cfg)
        elif body.get("pending"):                         # état perdu : reprise à partir de la demande renvoyée
            out = resume_without_checkpoint(body["pending"], body["resume"])
        else:
            return JSONResponse({"thread_id": thread_id, "error": "Aucune demande en attente pour ce fil."},
                                status_code=409)
    elif not body.get("question") or not body.get("customer_id"):
        return JSONResponse({"thread_id": thread_id, "error": "Requête incomplète : question et client attendus "
                             f"(JSON customer_id/question, ou texte + en-tête {CUSTOMER_HEADER})."}, status_code=400)
    else:
        out = await GRAPH.ainvoke(initial_state(body["customer_id"], body["question"]), cfg)
    pending = out["__interrupt__"][0].value if "__interrupt__" in out else None
    return JSONResponse({"thread_id": thread_id, "intent": out.get("intent"), "answer": out.get("answer"),
                         "trace": out.get("trace", []), "pending_approval": pending})


async def responses(request: Request) -> Response:
    """Protocole « responses » des hosted agents Foundry (playground) : même graphe, réponse au format Responses.

    Le fil LangGraph suit la conversation Foundry (ou previous_response_id). Une demande en attente de validation est
    signalée dans le texte ; la décision se prend par l'API (/approvals) ou make azure-ask.
    """
    from shopassist_domain import responses_api
    try:
        body = json.loads(await request.body() or b"{}")
    except ValueError:
        body = {}
    question = responses_api.input_text(body)
    customer = responses_api.customer({k.lower(): v for k, v in request.headers.items()})
    if not question or not customer:
        status, ctype, out = responses_api.error(
            "Question et client attendus (texte, et en-tête x-client-customer-id ou PLAYGROUND_CUSTOMER_ID).")
        return Response(out, status_code=status, media_type=ctype)
    conv = responses_api.conversation_id(body)
    result = await _invoke({"customer_id": customer, "question": question,
                            "thread_id": f"pg-{conv}"[:64] if conv else None})
    data = json.loads(result.body)
    text = data.get("answer") or data.get("error") or "(pas de réponse)"
    if data.get("pending_approval"):
        text += "\n\n(Demande transmise à un conseiller pour validation.)"
    status, ctype, out = responses_api.reply(text, body)
    return Response(out, status_code=status, media_type=ctype)


async def ping(_: Request) -> JSONResponse:
    return JSONResponse({"status": "Healthy"})


app = Starlette(routes=[Route("/invocations", invocations, methods=["POST"]),
                        Route("/responses", responses, methods=["POST"]), Route("/ping", ping),
                        Route("/readiness", ping)])   # /readiness : contrôle de santé des hosted agents Foundry

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
