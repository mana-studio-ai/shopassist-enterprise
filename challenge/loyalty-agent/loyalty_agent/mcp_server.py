"""Serveur MCP Fidélité : outils get_points et grant_gesture (SDK MCP Python 2.x, streamable HTTP).

Sur AWS, il tourne dans son propre runtime (protocole MCP) derrière la passerelle : la cible « loyalty-tools » expose
loyalty-tools___get_points et loyalty-tools___grant_gesture, et la politique Cedar (policies/cedar/loyalty.cedar)
décide de chaque appel. Le client authentifié arrive dans l'en-tête x-customer-id (posé par la passerelle).
"""
from __future__ import annotations

import contextvars
import os

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from shopassist_domain.agentcore import PingMiddleware, customer_from_headers

from . import logic

STRICT = os.getenv("STRICT_IDENTITY", "true").lower() != "false"
_caller: contextvars.ContextVar[str | None] = contextvars.ContextVar("caller_customer_id", default=None)

mcp = MCPServer(name="shopassist-loyalty", version="1.0.0",
                instructions="Points de fidélité et gestes commerciaux plafonnés à 20 € des clients de la boutique.")


def _identity_error(customer_id: str) -> dict | None:
    if not STRICT:
        return None
    caller = _caller.get()
    if not caller:
        return {"error": "Identité du client absente."}
    if caller != customer_id:
        return {"error": "Accès refusé : ce client n'est pas le client connecté."}
    return None


@mcp.tool()
def get_points(customer_id: str) -> dict:
    """Solde de points de fidélité d'un client."""
    return _identity_error(customer_id) or logic.get_points(customer_id)


@mcp.tool()
def grant_gesture(customer_id: str, amount: int) -> dict:
    """Accorde un geste commercial (bon d'achat, en euros entiers) à un client. Plafonné à 20 € : au-delà, validation
    humaine. Le montant est un entier : la politique Cedar de la passerelle le compare au plafond."""
    return _identity_error(customer_id) or logic.grant_gesture(customer_id, int(amount))


class IdentityMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        token = _caller.set(customer_from_headers(dict(scope.get("headers") or [])))
        try:
            return await self.app(scope, receive, send)
        finally:
            _caller.reset(token)


def transport_security() -> TransportSecuritySettings:
    extra = [h.strip() for h in os.getenv("MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    if "*" in extra:          # AgentCore Runtime : l'hôte n'est pas connu d'avance, le runtime authentifie l'appel
        return TransportSecuritySettings(enable_dns_rebinding_protection=False)
    return TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                     allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*", *extra],
                                     allowed_origins=["http://127.0.0.1:*", "http://localhost:*",
                                                      *(f"http://{h}" for h in extra)])


def app():
    return PingMiddleware(IdentityMiddleware(mcp.streamable_http_app(transport_security=transport_security())))
