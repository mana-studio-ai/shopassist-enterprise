"""Règles de l'agent Fidélité (défi final, module 18).

Le plafond de 20 € est appliqué trois fois (défense en profondeur) :
1. par l'agent, qui ne demande jamais un geste au-delà et renvoie la demande en validation humaine ;
2. par la plateforme : la politique Cedar de la passerelle refuse grant_gesture au-delà de 20 € (AWS) ;
3. par le serveur d'outils, qui refuse tout montant au-delà du plafond.
"""
from __future__ import annotations

import re

from shopassist_domain import LOYALTY_GESTURE_MAX_EUR

STANDARD_GESTURE_EUR = 15.0                  # geste proposé quand le client ne donne pas de montant
POINTS = {"C001": 1840, "C002": 320, "C003": 75, "C004": 5210}


def get_points(customer_id: str) -> dict:
    return {"customer_id": customer_id, "points": POINTS.get(customer_id, 0)}


def gesture_decision(amount: float) -> dict:
    """Décision de l'agent, avant tout appel d'outil : accordable par l'agent, ou validation humaine."""
    if amount <= 0:
        return {"decision": "rejected", "reason": "montant invalide"}
    if amount > LOYALTY_GESTURE_MAX_EUR:
        return {"decision": "needs_approval", "amount": amount, "limit": LOYALTY_GESTURE_MAX_EUR}
    return {"decision": "grant", "amount": amount}


def grant_gesture(customer_id: str, amount: float) -> dict:
    """Outil grant_gesture (serveur MCP) : dernière défense, indépendante de l'agent et de la passerelle."""
    if amount <= 0 or amount > LOYALTY_GESTURE_MAX_EUR:
        return {"status": "refused", "reason": f"montant hors plafond ({LOYALTY_GESTURE_MAX_EUR:.0f} € maximum)"}
    return {"status": "granted", "customer_id": customer_id, "amount": amount}


_AMOUNT = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:€|eur\b|euros?)", re.I)
# Un geste demandé sans montant : le mot doit désigner un geste, pas seulement le programme (« points pour un bon
# d'achat » est une question sur les règles, pas une demande).
_GESTURE = re.compile(r"geste|compens|dédommag", re.I)


def requested_amount(text: str) -> float | None:
    """Montant demandé par le client (total des montants cités). Sans montant, un geste demandé vaut le geste standard."""
    if amounts := [float(x.replace(",", ".")) for x in _AMOUNT.findall(text)]:
        return float(round(sum(amounts)))       # euros entiers (la politique Cedar compare des entiers)                     # plusieurs montants : leur total (pas de fractionnement du plafond)
    return STANDARD_GESTURE_EUR if _GESTURE.search(text) else None
