"""Règles métier de ShopAssist. Elles sont appliquées par le code et par la plateforme, jamais par le prompt seul."""
from __future__ import annotations

from datetime import date

REFUND_AUTO_APPROVAL_LIMIT_EUR = 100.0     # au-delà : validation humaine obligatoire
LATE_DELIVERY_GESTURE_EUR = 10.0           # geste commercial pour un retard de plus de 5 jours ouvrés
LOYALTY_GESTURE_MAX_EUR = 20.0             # plafond de l'agent Fidélité (capstone)
SENSITIVE_ACTIONS_BUDGET_PER_SESSION = 3   # budget d'actions sensibles par session (module 11)


class AccessDenied(Exception):
    """L'appelant n'a pas le droit d'accéder à cette ressource."""


class NotFound(Exception):
    """La ressource n'existe pas (ou n'est pas visible par l'appelant)."""


def refund_decision(amount: float) -> str:
    """Retourne 'auto_approved' sous le seuil, sinon 'needs_approval'."""
    if amount <= 0:
        raise ValueError("Le montant d'un remboursement doit être positif.")
    return "auto_approved" if amount <= REFUND_AUTO_APPROVAL_LIMIT_EUR else "needs_approval"


def delay_days(promised: str | None, delivered: str | None, today: str | None = None) -> int | None:
    """Nombre de jours de retard par rapport à la date promise (None si pas de date promise)."""
    if not promised:
        return None
    end = delivered or today or date.today().isoformat()
    return max(0, (date.fromisoformat(end) - date.fromisoformat(promised)).days)
