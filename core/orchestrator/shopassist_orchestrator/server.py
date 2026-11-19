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

from .graph import build_graph, resume_without_checkpoint

GRAPH = build_graph()


async def invocations(request: Request) -> JSONResponse:
    body = await request.json()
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
        out = await GRAPH.ainvoke({"customer_id": body["customer_id"], "question": body["question"]}, cfg)
    pending = out["__interrupt__"][0].value if "__interrupt__" in out else None
    return JSONResponse({"thread_id": thread_id, "intent": out.get("intent"), "answer": out.get("answer"),
                         "trace": out.get("trace", []), "pending_approval": pending})


async def ping(_: Request) -> JSONResponse:
    return JSONResponse({"status": "Healthy"})


app = Starlette(routes=[Route("/invocations", invocations, methods=["POST"]), Route("/ping", ping)])

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
