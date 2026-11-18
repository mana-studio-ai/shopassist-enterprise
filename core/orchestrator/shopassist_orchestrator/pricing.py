"""Coût des appels de modèle, à partir de config/prices.yaml (prix par identifiant de modèle).

Chaque étape de trace qui consomme des tokens (routage, appel d'agent) porte son coût en euros ; l'API en fait la
somme (champ cost_eur du tour). La version naïve du module 1 ne suit pas le coût : COST_TRACKING=false.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml


def tracking() -> bool:
    return os.getenv("COST_TRACKING", "true").lower() != "false"


@lru_cache(maxsize=1)
def prices() -> dict:
    path = Path(os.getenv("PRICES_FILE", Path(__file__).parents[3] / "config" / "prices.yaml"))
    try:
        return yaml.safe_load(path.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return {}


def cost_eur(model: str | None, usage: dict | None) -> float | None:
    """Coût en euros d'un appel ; 0 pour un modèle factice ; None si le coût n'est pas suivi ou pas calculable."""
    if not tracking() or not usage:
        return None
    if str(model or "").startswith("fake"):
        return 0.0
    tokens_in, tokens_out = usage.get("inputTokens", 0) or 0, usage.get("outputTokens", 0) or 0
    p = prices()
    if (entry := (p.get("by_model") or {}).get(model)) is not None:
        rate = float(p.get("usd_eur", 1.0))
        return round((tokens_in * entry["in_usd"] + tokens_out * entry["out_usd"]) / 1e6 * rate, 6)
    if (main := (p.get("models") or {}).get("main")) is not None:     # modèle inconnu : prix indicatif « main »
        return round((tokens_in * main["in"] + tokens_out * main["out"]) / 1e6, 6)
    return None
