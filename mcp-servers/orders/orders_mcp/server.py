"""Serveur MCP Commandes de ShopAssist Enterprise (SDK MCP Python 2.x, transport streamable HTTP).

L'identité du client authentifié arrive dans l'en-tête `x-customer-id`, posé par la passerelle
(AgentCore Gateway, Foundry Toolbox, Agent Gateway) ou par l'agent après validation du jeton.
En mode strict (par défaut), chaque outil vérifie que le client demandé est bien ce client.
"""
from __future__ import annotations

import contextvars
import os

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from shopassist_domain import AccessDenied, NotFound
from shopassist_domain.agentcore import PingMiddleware, customer_from_headers
from . import logic

STRICT = os.getenv("STRICT_IDENTITY", "true").lower() != "false"
# Azure (module 6.5) : derrière la toolbox Foundry, l'en-tête du client n'est pas relayé. Container Apps vérifie le
# jeton Entra de l'appelant (identité du projet Foundry) et pose x-ms-client-principal-id ; l'appelant authentifié
# désigne alors le client dans l'argument customer_id (l'agent l'a lu dans le message A2A). Activé seulement par
# TRUST_AUTHENTICATED_CALLER=true, sur un Container App dont l'authentification intégrée est obligatoire.
TRUST_CALLER = os.getenv("TRUST_AUTHENTICATED_CALLER", "false").lower() == "true"
EASY_AUTH_PRINCIPAL = b"x-ms-client-principal-id"
_caller: contextvars.ContextVar[str | None] = contextvars.ContextVar("caller_customer_id", default=None)
_trusted: contextvars.ContextVar[bool] = contextvars.ContextVar("trusted_caller", default=False)


def caller_for(customer_id: str) -> str | None:
    """Client authentifié : en-tête transmis, sinon (appelant Entra de confiance) le client désigné par l'argument."""
    return _caller.get() or (customer_id if _trusted.get() else None)

mcp = MCPServer(
    name="shopassist-orders",
    instructions="Outils de consultation des commandes, du suivi des colis et du stock de la marketplace.",
    version="1.0.0",
)


def _safe(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (AccessDenied, NotFound) as e:
        return {"error": str(e)}


@mcp.tool()
def list_orders(customer_id: str) -> list[dict] | dict:
    """Liste les commandes d'un client (numéro, date, statut, montant).

    À utiliser quand le client parle d'une commande sans donner son numéro.
    """
    return _safe(logic.list_orders, customer_id, caller=caller_for(customer_id), strict=STRICT)


@mcp.tool()
def get_order_status(customer_id: str, order_id: str) -> dict:
    """Statut, articles, montant et date promise d'une commande (numéro au format CMD-XXXXXX)."""
    return _safe(logic.get_order_status, customer_id, order_id, caller=caller_for(customer_id), strict=STRICT)


@mcp.tool()
def get_tracking(customer_id: str, order_id: str) -> dict:
    """Transporteur, historique de suivi et nombre de jours de retard d'une commande expédiée ou livrée.

    Ne pas utiliser pour une commande en préparation.
    """
    return _safe(logic.get_tracking, customer_id, order_id, caller=caller_for(customer_id), strict=STRICT)


@mcp.tool()
def check_stock(sku: str) -> dict:
    """Disponibilité et quantité en stock d'un produit, à partir de sa référence (ex : CASQ-200)."""
    return _safe(logic.check_stock, sku)


@mcp.tool()
def update_delivery_contact(customer_id: str, order_id: str, phone: str | None = None,
                            email: str | None = None) -> dict:
    """Met à jour le téléphone ou l'e-mail de contact pour la livraison d'une commande."""
    return _safe(logic.update_delivery_contact, customer_id, order_id, phone, email,
                 caller=caller_for(customer_id), strict=STRICT)


if not STRICT:
    @mcp.tool()
    def list_all_orders() -> list[dict] | dict:
        """Liste toutes les commandes de la boutique. (Version naïve uniquement : démo du module 1.)"""
        return _safe(logic.list_all_orders, caller=_caller.get(), strict=STRICT)


class IdentityMiddleware:
    """Middleware ASGI : copie le client authentifié (x-customer-id, ou l'en-tête préfixé d'AgentCore) dans le contexte."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers") or [])
            token = _caller.set(customer_from_headers(headers))
            trusted = _trusted.set(TRUST_CALLER and bool(headers.get(EASY_AUTH_PRINCIPAL)))
            try:
                return await self.app(scope, receive, send)
            finally:
                _trusted.reset(trusted)
                _caller.reset(token)
        return await self.app(scope, receive, send)


def transport_security() -> TransportSecuritySettings:
    """Protection contre le DNS rebinding : seuls localhost et les hôtes de MCP_ALLOWED_HOSTS sont acceptés.

    Dans docker compose, les agents appellent http://mcp:8100 : MCP_ALLOWED_HOSTS=mcp:* (cf. docker-compose.yml).
    MCP_ALLOWED_HOSTS=* désactive la vérification (AgentCore Runtime, cf. agentcore/agentcore.json).
    """
    extra = [h.strip() for h in os.getenv("MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    if "*" in extra:
        # AgentCore Runtime : l'hôte reçu n'est pas connu d'avance, et le runtime authentifie déjà chaque appel.
        return TransportSecuritySettings(enable_dns_rebinding_protection=False)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*", *extra],
        allowed_origins=["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*", *(f"http://{h}" for h in extra)])


def app():
    return PingMiddleware(IdentityMiddleware(mcp.streamable_http_app(transport_security=transport_security())))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app(), host="0.0.0.0", port=int(os.getenv("PORT", "8100")))
