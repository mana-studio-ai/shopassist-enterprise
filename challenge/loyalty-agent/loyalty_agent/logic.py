"""Règles de l'agent Fidélité. Le plafond est aussi appliqué par une politique sur l'outil (défense en profondeur)."""
from __future__ import annotations

import re

from shopassist_domain import LOYALTY_GESTURE_MAX_EUR

POINTS = {"C001": 1840, "C002": 320, "C003": 75, "C004": 5210}


def get_points(customer_id: str) -> dict:
    return {"customer_id": customer_id, "points": POINTS.get(customer_id, 0)}


def grant_gesture(customer_id: str, amount: float, approved: bool = False) -> dict:
    if amount <= 0:
        return {"status": "rejected", "reason": "montant invalide"}
    if amount > LOYALTY_GESTURE_MAX_EUR and not approved:
        return {"status": "needs_approval", "amount": amount, "limit": LOYALTY_GESTURE_MAX_EUR}
    return {"status": "granted", "customer_id": customer_id, "amount": amount}


def handle(text: str, customer_id: str) -> str:
    """Interprétation simple (modèle factice) : un montant demandé → geste, sinon → solde de points."""
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:€|euros?)", text)
    if m:
        r = grant_gesture(customer_id, float(m.group(1).replace(",", ".")))
        if r["status"] == "granted":
            return f"Geste commercial de {r['amount']:.2f} € accordé."
        if r["status"] == "needs_approval":
            return f"Un geste de {r['amount']:.2f} € dépasse le plafond de {r['limit']:.0f} € : un conseiller doit valider."
        return "Je ne peux pas accorder ce geste."
    p = get_points(customer_id)
    return f"Vous avez {p['points']} points de fidélité."
