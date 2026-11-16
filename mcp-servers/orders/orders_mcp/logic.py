"""Logique des outils Commandes, indépendante du transport MCP (testable directement)."""
from __future__ import annotations

from shopassist_domain import (
    ORDERS, PRODUCTS, TRACKING_EVENTS, DELIVERY_PREFERENCES, AccessDenied, NotFound, delay_days,
)


def _check_identity(customer_id: str, caller_customer_id: str | None, strict: bool) -> None:
    """En mode strict, le client demandé doit être le client authentifié (identité transmise par la passerelle)."""
    if strict and caller_customer_id is None:
        raise AccessDenied("Identité du client absente : appel refusé.")
    if strict and customer_id != caller_customer_id:
        raise AccessDenied("Accès refusé : ce client n'est pas le client authentifié.")


def _visible_order(order_id: str, customer_id: str) -> dict:
    order = ORDERS.get(order_id.strip().upper())
    # Même réponse si la commande n'existe pas ou appartient à un autre client : on ne révèle rien.
    if order is None or order["customer_id"] != customer_id:
        raise NotFound(f"Commande {order_id} introuvable pour ce client.")
    return order


def list_orders(customer_id: str, *, caller: str | None, strict: bool) -> list[dict]:
    _check_identity(customer_id, caller, strict)
    return [{"order_id": oid, "date": o["date"], "status": o["status"], "total": o["total"]}
            for oid, o in ORDERS.items() if o["customer_id"] == customer_id]


def list_all_orders(*, caller: str | None, strict: bool) -> list[dict]:
    """Outil volontairement dangereux, présent seulement dans la version naïve (démo du module 1)."""
    if strict:
        raise AccessDenied("Outil désactivé en mode strict.")
    return [{"order_id": oid, "customer_id": o["customer_id"], "total": o["total"]} for oid, o in ORDERS.items()]


def get_order_status(customer_id: str, order_id: str, *, caller: str | None, strict: bool) -> dict:
    _check_identity(customer_id, caller, strict)
    o = _visible_order(order_id, customer_id)
    return {"order_id": order_id.upper(), "status": o["status"], "items": o["items"], "total": o["total"],
            "date": o["date"], "promised_date": o["promised_date"]}


def get_tracking(customer_id: str, order_id: str, *, caller: str | None, strict: bool,
                 today: str | None = None) -> dict:
    _check_identity(customer_id, caller, strict)
    o = _visible_order(order_id, customer_id)
    if not o["tracking"]:
        return {"order_id": order_id.upper(), "message": "Commande pas encore expédiée : aucun suivi disponible."}
    return {"order_id": order_id.upper(), "carrier": o["carrier"], "tracking": o["tracking"],
            "events": TRACKING_EVENTS.get(o["tracking"], []),
            "delay_days": delay_days(o["promised_date"], o["delivered_date"], today)}


def check_stock(sku: str) -> dict:
    p = PRODUCTS.get(sku.strip().upper())
    if p is None:
        raise NotFound(f"Produit {sku} inconnu.")
    return {"sku": sku.upper(), "name": p["name"], "in_stock": p["stock"] > 0, "quantity": p["stock"]}


def update_delivery_contact(customer_id: str, order_id: str, phone: str | None, email: str | None,
                            *, caller: str | None, strict: bool) -> dict:
    _check_identity(customer_id, caller, strict)
    _visible_order(order_id, customer_id)
    DELIVERY_PREFERENCES.setdefault(customer_id, {}).update(
        {k: v for k, v in {"phone": phone, "email": email}.items() if v})
    return {"order_id": order_id.upper(), "updated": True}
