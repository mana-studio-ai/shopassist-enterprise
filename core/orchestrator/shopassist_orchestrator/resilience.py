"""Fiabilité (module 16) : budget de temps par étape, nouvelles tentatives, validation des réponses, chaos contrôlé.

Les protections :
- un budget de temps par appel d'agent (toutes tentatives comprises), lu dans le catalogue (`budget_s`) ;
- des nouvelles tentatives avec backoff exponentiel et jitter, seulement pour les agents en lecture seule :
  un remboursement ne se rejoue jamais (l'action n'est pas idempotente) ;
- une réponse d'agent vide ou tronquée est un échec, pas une réponse à relayer ;
- le disjoncteur (graph.CircuitBreaker) et le mode dégradé prennent le relais.

Le chaos (expériences du module 16.5) est activé par l'API d'administration, jamais par une variable de production :
    POST /admin/chaos?target=orders&kind=slow&delay=40     agent lent
    POST /admin/chaos?target=knowledge&kind=invalid        réponse tronquée
    POST /admin/chaos?target=refund&kind=error             panne (503)
    POST /admin/chaos?target=router&kind=down              modèle du routeur indisponible
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import time

READ_ONLY_AGENTS = {"orders", "knowledge", "analyst"}     # jamais refund : une décision ne se rejoue pas
KINDS = {"slow", "error", "invalid", "down"}
CHAOS: dict[str, dict] = {}                                # cible -> {"kind", "delay_s", "since"}
TRUNCATED = '{"status": "en_cours", "tracking": {"carrier": "Colissimo", "events": [{"date": "2026-12-1'


def settings() -> dict:
    return {"attempts": int(os.getenv("RETRY_ATTEMPTS", "3")), "base_s": float(os.getenv("RETRY_BASE_S", "0.5")),
            "cap_s": float(os.getenv("RETRY_CAP_S", "4")), "budget_s": float(os.getenv("STEP_BUDGET_S", "25"))}


def backoff_s(attempt: int, rng: random.Random | None = None) -> float:
    """Attente avant la tentative suivante : exponentielle plafonnée, avec « full jitter » (tirage entre 0 et le
    plafond) pour que des centaines de clients ne relancent pas tous au même instant."""
    s = settings()
    ceiling = min(s["cap_s"], s["base_s"] * 2 ** attempt)
    return (rng or random).uniform(0, ceiling)


def attempts_for(agent: str) -> int:
    return settings()["attempts"] if agent in READ_ONLY_AGENTS else 1


def invalid_reason(text: str) -> str | None:
    """Réponse inutilisable : vide, ou données brutes tronquées (JSON qui ne se termine pas)."""
    t = (text or "").strip()
    if not t:
        return "réponse vide"
    if t[0] in "{[":
        try:
            json.loads(t)
        except ValueError:
            return "réponse tronquée (JSON incomplet)"
    return None


# --- Chaos ----------------------------------------------------------------------------------------------------
def set_chaos(target: str, kind: str, delay_s: float = 0.0, active: bool = True) -> dict:
    if not active:
        CHAOS.pop(target, None) if target != "all" else CHAOS.clear()
    else:
        if kind not in KINDS:
            raise ValueError(f"type d'expérience inconnu : {kind} ({', '.join(sorted(KINDS))})")
        CHAOS[target] = {"kind": kind, "delay_s": delay_s, "since": time.time()}
    return dict(CHAOS)


def chaos_for(target: str) -> dict | None:
    return CHAOS.get(target)


async def inject_before(target: str) -> None:
    """Avant l'appel : lenteur ou panne simulées."""
    c = chaos_for(target)
    if not c:
        return
    if c["kind"] == "slow":
        await asyncio.sleep(c["delay_s"])
    elif c["kind"] in ("error", "down"):
        from .a2a_client import AgentUnavailable
        raise AgentUnavailable("HTTPStatusError : 503 Service Unavailable (expérience de chaos)")


def inject_after(target: str, result: dict) -> dict:
    """Après l'appel : réponse tronquée simulée."""
    c = chaos_for(target)
    if c and c["kind"] == "invalid":
        return {**result, "text": TRUNCATED}
    return result
