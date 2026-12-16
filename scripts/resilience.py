"""Fiabilité (module 16), sur la pile locale : carte des protections, questions avec la trace de fiabilité,
expériences de chaos. L'API locale embarque le graphe : les expériences s'activent par son API d'administration.

    make reliability-map                     carte des défaillances et des protections en place
    make ask Q="…" [AS=sarah|karim|ops]      une question, la réponse et les étapes de fiabilité de la trace
    make chaos TARGET=orders KIND=slow DELAY=40 · make chaos-stop [TARGET=…] · make chaos-status
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import uuid

import httpx

API = os.getenv("API_URL", "http://localhost:8080")
USERS = {"sarah": "C001", "karim": "C002", "ops": "OPS"}
STATES = {"closed": "fermé", "open": "OUVERT", "half_open": "semi-ouvert"}


def status() -> dict:
    return httpx.get(f"{API}/admin/chaos", timeout=10).json()


def reliability_map(_a):
    s = status()
    st = s["settings"]
    rows = [
        ("Modèle indisponible", "routeur", f"bascule sur {s['router_fallback'] or '—'}, puis règles"),
        ("Agent lent", "tous", f"budget de {st['budget_s']:.0f} s par appel, nouvelles tentatives comprises"),
        ("Agent en panne", ", ".join(s["read_only_agents"]),
         f"{st['attempts']} tentatives, backoff {st['base_s']} s → {st['cap_s']:.0f} s max, avec jitter"),
        ("Agent en panne", "refund", "aucune nouvelle tentative (action non idempotente)"),
        ("Pannes répétées", "tous", f"disjoncteur : ouvert après {s['circuit']['failures']} échecs, "
                                    f"essai après {s['circuit']['cooldown_s']:.0f} s"),
        ("Réponse invalide", "tous", "réponse vide ou tronquée = échec"),
        ("Agent en boucle", "tous", f"budget de {s['token_budget']:,} tokens par conversation".replace(",", " ")
         if s.get("token_budget") else "aucun budget de tokens : à définir (CONVERSATION_TOKEN_BUDGET)"),
        ("Agent compromis", "tous", "bouton d'arrêt (module 11), mode dégradé"),
    ]
    print(f"{'DÉFAILLANCE':<22}{'AGENTS':<28}PROTECTION")
    for r in rows:
        print(f"{r[0]:<22}{r[1]:<28}{r[2]}")
    print("Disjoncteurs : " + " · ".join(f"{a} {STATES[v]}" for a, v in s["circuit"]["state"].items()))
    if s["chaos"]:
        print("Expériences actives : " + ", ".join(f"{t}={c['kind']}" for t, c in s["chaos"].items()))


def ask(a):
    started = time.perf_counter()
    r = httpx.post(f"{API}/chat/sync", timeout=300, json={"customer_id": USERS.get(a.user, a.user), "message": a.question,
                                                         "thread_id": a.thread or f"r-{uuid.uuid4().hex[:8]}"}).json()
    print(f"Intention : {r.get('intent')}")
    for st in r.get("trace", []):
        if st.get("step") == "route":
            fb = st.get("fallback")
            if fb and st.get("method") == "règles":
                print(f"  routeur  {short(fb['from'])} en échec, secours {short(fb['to'])} en échec → règles")
            elif fb:
                print(f"  routeur  {short(fb['from'])} en échec ({fb['reason'][:60]}) → bascule sur {short(fb['to'])}")
            elif st.get("method") == "règles":
                print("  routeur  modèle indisponible → règles")
            elif st.get("model"):
                print(f"  routeur  {short(st['model'])}")
        elif st.get("step") == "a2a":
            for i, t in enumerate(st.get("attempts") or [], 1):
                wait = f" · attente {t['backoff_s']} s" if t.get("backoff_s") is not None else ""
                print(f"  {st['agent']:<8} tentative {i} : {'ok' if t['ok'] else t.get('error', 'échec')} ({t['s']} s){wait}")
            state = "ok" if st.get("ok") else f"échec : {st.get('error', '')[:70]}"
            circuit = f" · disjoncteur {STATES[st['circuit']]}" if st.get("circuit") else ""
            print(f"  {st['agent']:<8} {state}{circuit}")
        elif st.get("step") == "degraded":
            print("  mode dégradé")
    print(f"Réponse : {r.get('answer')}")
    print(f"({time.perf_counter() - started:.1f} s)")


def short(model: str) -> str:
    return model.removeprefix("eu.amazon.").removesuffix("-v1:0")


def chaos(a):
    r = httpx.post(f"{API}/admin/chaos", params={"target": a.target, "kind": a.kind, "delay": a.delay, "active": not a.stop},
                   timeout=10)
    if not r.is_success:
        sys.exit(r.json().get("detail"))
    if a.stop:
        print(f"Expérience arrêtée : {a.target}")
    else:
        what = {"slow": f"répond en {a.delay:.0f} s", "error": "répond 503", "invalid": "renvoie une réponse tronquée",
                "down": "modèle indisponible"}[a.kind]
        if a.target == "router":
            what = {"down": "modèle principal indisponible", "error": "fournisseur de modèles indisponible"}.get(a.kind, what)
        print(f"Expérience active : {a.target} {what}")


def chaos_status(_a):
    s = status()
    print("Aucune expérience active" if not s["chaos"] else
          "\n".join(f"{t} : {c['kind']}" + (f" ({c['delay_s']:.0f} s)" if c["kind"] == "slow" else "") for t, c in s["chaos"].items()))
    print("Disjoncteurs : " + " · ".join(f"{a} {STATES[v]}" for a, v in s["circuit"]["state"].items()))


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(required=True)
    sub.add_parser("map").set_defaults(fn=reliability_map)
    q = sub.add_parser("ask")
    q.add_argument("question"), q.add_argument("--user", default="sarah"), q.add_argument("--thread")
    q.set_defaults(fn=ask)
    c = sub.add_parser("chaos")
    c.add_argument("--target", required=True), c.add_argument("--kind", default="error")
    c.add_argument("--delay", type=float, default=40), c.add_argument("--stop", action="store_true")
    c.set_defaults(fn=chaos)
    sub.add_parser("status").set_defaults(fn=chaos_status)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
