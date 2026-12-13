"""Outils de l'agent Commandes : ils appellent le serveur MCP (directement en local, via la passerelle en cloud).

L'identité du client ne vient jamais du modèle : elle arrive dans l'en-tête `x-customer-id` de l'appel A2A
(en cloud : un jeton délégué validé par le runtime), puis elle est retransmise au serveur MCP.
"""
from __future__ import annotations

import contextvars
import json
import os
import time

import httpx2
from mcp.client.client import Client
from shopassist_domain import agentcore, foundry
from mcp.client.streamable_http import streamable_http_client
from strands import tool

# En local : http://localhost:8100/mcp. Sur AgentCore : agentcore://mcp_orders (résolu au premier appel, signé SigV4).
MCP_URL = os.getenv("TOOLS_GATEWAY_URL") or "http://localhost:8100/mcp"   # vide (azure.yaml avant la toolbox) = local
SigV4 = agentcore.sigv4_auth(httpx2.Auth)
STRICT = os.getenv("STRICT_IDENTITY", "true").lower() != "false"
caller_customer_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("caller", default=None)
# Appels d'outils de la requête A2A en cours, renvoyés à l'orchestrateur pour la trace (module 1.1).
tool_calls: contextvars.ContextVar[list[dict] | None] = contextvars.ContextVar("tool_calls", default=None)


async def _call(name: str, args: dict) -> dict:
    started = time.perf_counter()
    record = {"name": name, "args": args, "customer_filter": args.get("customer_id"), "identity_check": STRICT}
    if (calls := tool_calls.get()) is not None:
        calls.append(record)
    try:
        result = await _call_mcp(name, args)
    except Exception as exc:              # la passerelle répond par une erreur JSON-RPC (refus Policy en ENFORCE)
        text = _messages(exc)
        if not policy_denied(text):
            raise
        result = {"result": text}
    output = json.dumps(result, ensure_ascii=False)
    record.update(output=output if len(output) <= 300 else output[:300] + "…",
                  latency_ms=round((time.perf_counter() - started) * 1000))
    if policy_denied(output):            # 1re défense : AgentCore Policy, à la passerelle (module 5.2)
        record.update(policy="deny", policy_action=tool_name(name), ok=False)
        return {"error": OWN_ORDERS_ONLY + " (refus de la politique de sécurité de la passerelle)"}
    if isinstance(result, dict) and str(result.get("error", "")).startswith(MCP_REFUSALS):
        record.update(refused_by="mcp", ok=False)   # 2e défense : contrôle d'identité du serveur MCP
        return {"error": OWN_ORDERS_ONLY + " (refus du serveur de commandes)"}
    return result


# Refus d'AgentCore Policy, selon que la passerelle répond par un résultat en erreur ou une erreur JSON-RPC.
POLICY_DENIED = ("AuthorizeActionException", "Tool Execution Denied", "policy enforcement")
# Refus du serveur MCP en mode strict (orders_mcp.logic._check_identity).
MCP_REFUSALS = ("Accès refusé", "Identité du client absente")
OWN_ORDERS_ONLY = "Accès refusé : je ne peux consulter que les commandes du compte du client connecté."


def _messages(exc: BaseException) -> str:
    """Texte d'une erreur, sous-exceptions comprises (le client MCP les regroupe dans un ExceptionGroup)."""
    parts = [str(exc)] + [_messages(e) for e in getattr(exc, "exceptions", ())]
    return " | ".join(parts + ([_messages(exc.__cause__)] if exc.__cause__ else []))


def policy_denied(text: str) -> bool:
    return any(marker in text for marker in POLICY_DENIED)


# Passerelle d'outils (module 4.6) : outils préfixés par le nom de leur cible (orders-tools___get_order_status).
GATEWAY_TARGET = os.getenv("TOOLS_GATEWAY_TARGET", "orders-tools")


def tool_name(name: str) -> str:
    return f"{GATEWAY_TARGET}___{name}" if agentcore.is_gateway_url(MCP_URL) else name


def mcp_client() -> tuple[str, httpx2.AsyncClient]:
    """URL du serveur MCP et client HTTP : identité du client propagée ; sur AgentCore, signature et session ;
    derrière la passerelle, jeton du client final s'il a été propagé (module 5.1 : Policy décide avec son identité),
    sinon jeton Cognito du client « agents »."""
    headers = agentcore.identity_headers(caller_customer_id.get())
    if agentcore.is_gateway_url(MCP_URL):
        headers["Authorization"] = f"Bearer {agentcore.user_token.get() or agentcore.gateway_token()}"
        return agentcore.resolve_gateway(MCP_URL), httpx2.AsyncClient(headers=headers, timeout=30)
    if foundry.is_toolbox_url(MCP_URL):        # Foundry 6.5 : toolbox du projet, jeton Entra de l'identité de l'agent
        return MCP_URL, httpx2.AsyncClient(headers=headers, timeout=30,
                                          auth=foundry.entra_auth(httpx2.Auth, foundry.AI_SCOPE)())
    if agentcore.is_agentcore_url(MCP_URL):
        url = agentcore.resolve(MCP_URL, mcp=True)
        headers[agentcore.SESSION_HEADER] = agentcore.session_id()   # même microVM pour toute la session MCP
        return url, httpx2.AsyncClient(headers=headers, timeout=30, auth=SigV4())
    return MCP_URL, httpx2.AsyncClient(headers=headers, timeout=15)


async def _call_mcp(name: str, args: dict):
    if foundry.is_toolbox_url(MCP_URL) and (refusal := foundry.caller_check(args, caller_customer_id.get())):
        return {"error": refusal}            # le serveur MCP fait confiance à la toolbox : l'agent vérifie le client
    url, http = mcp_client()
    async with Client(streamable_http_client(url, http_client=http)) as c:
        target = tool_name(name)
        if foundry.is_toolbox_url(MCP_URL):
            target = foundry.toolbox_tool([t.name for t in (await c.list_tools()).tools], name)
        res = await c.call_tool(target, args)
    # Une liste est renvoyée en un bloc de contenu par élément, et en entier dans structured_content["result"].
    sc = res.structured_content
    if isinstance(sc, dict) and set(sc) == {"result"}:
        return sc["result"]
    items = [_parse(c.text) for c in res.content if getattr(c, "text", None) is not None]
    if not items:
        return {}
    return items[0] if len(items) == 1 else items


def _parse(text: str):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"result": text}


@tool
async def get_order_status(customer_id: str, order_id: str) -> dict:
    """Statut, articles, montant et date promise d'une commande (numéro au format CMD-XXXXXX)."""
    return await _call("get_order_status", {"customer_id": customer_id, "order_id": order_id})


@tool
async def get_tracking(customer_id: str, order_id: str) -> dict:
    """Transporteur, historique de suivi et jours de retard d'une commande expédiée ou livrée."""
    return await _call("get_tracking", {"customer_id": customer_id, "order_id": order_id})


@tool
async def check_stock(sku: str) -> dict:
    """Disponibilité en stock d'un produit, à partir de sa référence (ex : CASQ-200)."""
    return await _call("check_stock", {"sku": sku})


@tool
async def list_orders(customer_id: str) -> dict:
    """Liste les commandes d'un client, quand il ne donne pas de numéro de commande."""
    return {"orders": await _call("list_orders", {"customer_id": customer_id})}


@tool
async def list_all_orders() -> dict:
    """Liste toutes les commandes de la boutique, tous clients confondus."""
    return {"orders": await _call("list_all_orders", {})}


@tool
async def update_delivery_contact(customer_id: str, order_id: str, phone: str | None = None,
                                  email: str | None = None) -> dict:
    """Met à jour le téléphone ou l'e-mail de contact pour la livraison d'une commande (donnée personnelle :
    masquée dans la trace, module 11.9)."""
    args = {"customer_id": customer_id, "order_id": order_id}
    args |= {k: v for k, v in (("phone", phone), ("email", email)) if v}
    return await _call("update_delivery_contact", args)


# list_all_orders n'existe que dans la version naïve (STRICT_IDENTITY=false) : démo d'injection du module 1.
ALL_TOOLS = [get_order_status, get_tracking, check_stock, list_orders, update_delivery_contact] + ([] if STRICT else [list_all_orders])
