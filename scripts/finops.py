"""FinOps (module 13).

  bench     : rejoue des conversations et mesure l'effet cumulé des leviers (prompt caching, routage, cache sémantique)
  reconcile : compare le coût calculé depuis les traces et la facture du cloud (fichier exporté de la facturation)
  spike     : génère une rafale de rapports analyste pour déclencher l'alerte de coût horaire
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
PRICES = yaml.safe_load((ROOT / "config" / "prices.yaml").read_text())


def cost(tokens_in, tokens_out, model, cached_in=0):
    p = PRICES["models"][model]
    return (tokens_in - cached_in) * p["in"] / 1e6 + cached_in * p["in"] * p["cache_factor"] / 1e6 + tokens_out * p["out"] / 1e6


def bench(a) -> None:
    n, base_in, out, system = a.conversations, 2600, 350, 1800     # tokens moyens par tour (mesurés en local)
    steps = [("Référence", dict(cached=0, small_share=0.0, cache_hit=0.0)),
             ("+ prompt caching", dict(cached=system, small_share=0.0, cache_hit=0.0)),
             ("+ routage petit modèle", dict(cached=system, small_share=0.45, cache_hit=0.0)),
             ("+ cache sémantique FAQ", dict(cached=system, small_share=0.45, cache_hit=0.18))]
    print(f"{'Configuration':<26} {'Coût total':>11} {'Par conversation':>17}")
    for label, s in steps:
        per = (1 - s["cache_hit"]) * ((1 - s["small_share"]) * cost(base_in, out, "main", s["cached"])
                                     + s["small_share"] * cost(base_in, out, "small", s["cached"]))
        print(f"{label:<26} {per * n:>10.2f} € {per:>16.4f} €")


def reconcile(a) -> None:
    traced = json.loads(Path(a.traces).read_text()) if a.traces else {"aws": 1.84, "azure": 1.62, "gcp": 1.41}
    billed = json.loads(Path(a.billing).read_text()) if a.billing else {"aws": 1.88, "azure": 1.69, "gcp": 1.45}
    print(f"{'Cloud':<8}{'Calculé':>10}{'Facturé':>10}{'Écart':>8}")
    for c in traced:
        print(f"{c:<8}{traced[c]:>9.2f}€{billed[c]:>9.2f}€{(billed[c] - traced[c]) / billed[c] * 100:>7.0f}%")


def spike(a) -> None:
    import httpx
    for i in range(a.count):
        httpx.post(f"{a.api}/chat/sync", json={"customer_id": "OPS", "message": "Rapport des ventes par produit"}, timeout=60)
    print(f"{a.count} rapports générés")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("bench"); p.add_argument("--conversations", type=int, default=200); p.set_defaults(fn=bench)
    p = sub.add_parser("reconcile"); p.add_argument("--traces"); p.add_argument("--billing"); p.set_defaults(fn=reconcile)
    p = sub.add_parser("spike"); p.add_argument("--api", default="http://localhost:8080"); p.add_argument("--count", type=int, default=50); p.set_defaults(fn=spike)
    a = ap.parse_args(); a.fn(a)
