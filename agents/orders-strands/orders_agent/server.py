"""Agent Commandes : Strands Agents, exposé en A2A (protocole 0.3, cf. docs/adr/0001)."""
from __future__ import annotations

import os

from strands import Agent
from strands.multiagent.a2a import A2AServer

from .tools import ALL_TOOLS, caller_customer_id

SYSTEM_PROMPT = (
    "Tu es l'agent Commandes de la marketplace ShopAssist. Tu réponds sur le statut des commandes, "
    "le suivi des colis et le stock. Utilise toujours les outils, n'invente jamais une information. "
    "Le client concerné est indiqué dans la demande (identifiant CXXX)."
)


def get_model():
    provider = os.getenv("LLM_PROVIDER", "fake")
    if provider == "fake":
        from .fake_model import FakeOrdersModel
        return FakeOrdersModel()
    if provider == "bedrock":
        from strands.models import BedrockModel
        return BedrockModel(model_id=os.environ["BEDROCK_MODEL_MAIN"], region_name=os.getenv("AWS_REGION"))
    raise ValueError(f"LLM_PROVIDER non géré par l'agent Commandes : {provider}")


def build_agent() -> Agent:
    return Agent(
        name="Agent Commandes",
        description="Statut des commandes, suivi des colis et stock.",
        model=get_model(),
        tools=ALL_TOOLS,
        system_prompt=SYSTEM_PROMPT,
        callback_handler=None,
    )


class IdentityMiddleware:
    """Copie l'en-tête x-customer-id de l'appel A2A dans le contexte, pour les outils."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        value = dict(scope.get("headers") or []).get(b"x-customer-id")
        token = caller_customer_id.set(value.decode() if value else None)
        try:
            return await self.app(scope, receive, send)
        finally:
            caller_customer_id.reset(token)


def app(port: int | None = None):
    port = port or int(os.getenv("PORT", "9001"))
    public = os.getenv("PUBLIC_URL", f"http://127.0.0.1:{port}/")
    # Un agent par conversation (context_id) : deux clients ne partagent jamais le même historique.
    server = A2AServer(agent_factory=lambda context_id: build_agent(), host="0.0.0.0", port=port,
                       http_url=public, serve_at_root=True, version="1.2.0",
                       skills=None, enable_a2a_compliant_streaming=True)
    return IdentityMiddleware(server.to_starlette_app())


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app(), host="0.0.0.0", port=int(os.getenv("PORT", "9001")))
