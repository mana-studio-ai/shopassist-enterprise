"""Défi final (module 18) : la conversation de Sarah avec l'agent Fidélité, telle que la Console l'envoie à l'API.

    make loyalty-demo BACKEND=aws
Deux demandes de Sarah (C001) : un geste pour un retard, puis 50 €. Pour chacune : la réponse, les étapes de la trace
(routage, agent, outil, décision), la latence et le coût. Puis le conseiller valide la demande en attente.
"""
from __future__ import annotations

import argparse
import sys

from apiclient import api_session, auth_headers

QUESTIONS = ["Ma commande est arrivée en retard, vous pouvez faire un geste ?", "Je veux 50 euros de bon d'achat."]


def step_line(s: dict) -> str | None:
    k = s.get("step")
    if k == "route":
        return f"routage     → {s.get('intent')} ({s.get('model', 'règles')})"
    if k == "a2a":
        return f"agent       → {s.get('agent')} ({'ok' if s.get('ok') else 'échec'}, {s.get('latency_ms', '?')} ms)"
    if k == "tool":
        args = ", ".join(f"{k}={int(v) if isinstance(v, float) and v.is_integer() else v}"
                         for k, v in (s.get("args") or {}).items())
        out = str(s.get("output") or "")
        status = next((w for w in ("granted", "refused", "points") if w in out), out[:40])
        return f"outil       → {s.get('name')}({args}) : {status}"
    if k == "policy":
        return f"politique   → {s.get('decision')} sur {s.get('tool')}"
    if k == "decision":
        return f"décision    → {s.get('decision')}" + (f" (plafond {s.get('limit'):.0f} €)" if s.get("limit") else "")
    if k == "human_approval":
        return f"conseiller  → {'validé' if s.get('approved') else 'refusé'}"
    return None


def show(r: dict) -> None:
    print(f"  Réponse : {r.get('answer')}")
    for s in r.get("trace") or []:
        if line := step_line(s):
            print(f"    {line}")
    cost = r.get("cost_eur")
    print(f"    {r.get('latency_ms', 0) / 1000:.1f} s" + (f" · {cost:.5f} €".replace(".", ",") if cost is not None else ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="local")
    a = ap.parse_args()
    auth = auth_headers(a.backend, "C001")
    pending = None
    with api_session(a.backend) as api:
        for q in QUESTIONS:
            print(f"\nSarah : {q}")
            r = api.post("/chat/sync", json={"customer_id": "C001", "message": q}, headers=auth).json()
            show(r)
            if r.get("pending_approval"):
                pending = r["thread_id"]
        if not pending:
            return 0
        waiting = [p for p in api.get("/approvals", headers=auth).json() if p["thread_id"] == pending]
        for p in waiting:
            print(f"\nApprobations : {p['order_id']} · {p['amount']:.2f} € · client {p['customer_id']}".replace(".", ","))
        r = api.post(f"/approvals/{pending}", json={"approved": True, "comment": "client fidèle"}, headers=auth).json()
        print("\nLe conseiller valide.")
        show(r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
