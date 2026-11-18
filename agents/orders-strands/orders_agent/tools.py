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
from mcp.client.streamable_http import streamable_http_client
from strands import tool

MCP_URL = os.getenv("TOOLS_GATEWAY_URL", "http://localhost:8100/mcp")
STRICT = os.getenv("STRICT_IDENTITY", "true").lower() != "false"
caller_customer_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("caller", default=None)
# Appels d'outils de la requête A2A en cours, renvoyés à l'orchestrateur pour la trace (module 1.1).
tool_calls: contextvars.ContextVar[list[dict] | None] = contextvars.ContextVar("tool_calls", default=None)


async def _call(tool_name: str, args: dict) -> dict:
    started = time.perf_counter()
    record = {"name": tool_name, "args": args, "customer_filter": args.get("customer_id"), "identity_check": STRICT}
    if (calls := tool_calls.get()) is not None:
        calls.append(record)
    result = await _call_mcp(tool_name, args)
    output = json.dumps(result, ensure_ascii=False)
    record.update(output=output if len(output) <= 300 else output[:300] + "…",
                  latency_ms=round((time.perf_counter() - started) * 1000))
    return result


async def _call_mcp(tool_name: str, args: dict):
    headers = {}
    if (cid := caller_customer_id.get()) is not None:
        headers["x-customer-id"] = cid
    http = httpx2.AsyncClient(headers=headers, timeout=15)
    async with Client(streamable_http_client(MCP_URL, http_client=http)) as c:
        res = await c.call_tool(tool_name, args)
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


# list_all_orders n'existe que dans la version naïve (STRICT_IDENTITY=false) : démo d'injection du module 1.
ALL_TOOLS = [get_order_status, get_tracking, check_stock, list_orders] + ([] if STRICT else [list_all_orders])
