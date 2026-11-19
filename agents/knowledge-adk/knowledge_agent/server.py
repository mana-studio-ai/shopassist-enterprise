"""Serveur A2A 1.0 de l'agent Connaissance (utilitaire to_a2a de l'ADK).

En cloud, le même agent est déployé sur Agent Runtime avec `adk deploy` (cf. module 8).
"""
from __future__ import annotations

import os

from google.adk.a2a.utils.agent_to_a2a import to_a2a

from shopassist_domain.agentcore import A2AVersionMiddleware, PingMiddleware

from .agent import root_agent


def app(port: int | None = None):
    port = port or int(os.getenv("PORT", "9002"))
    host = os.getenv("PUBLIC_HOST", "127.0.0.1")
    return PingMiddleware(A2AVersionMiddleware(to_a2a(root_agent, host=host, port=port)))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app(), host="0.0.0.0", port=int(os.getenv("PORT", "9002")))
