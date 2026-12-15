"""Rapport de canary (module 15.5) : des conversations envoyées à l'API de production, comparées par version.

Chaque réponse de l'API indique la version qui l'a servie (`release` : stable ou canary). Le rapport compare les deux
sur les critères de promotion : réponses justes, erreurs, latence p95, coût par conversation.
    make canary-report N=40          (API_URL = API de production, sinon la sortie Terraform api_url)
"""
from __future__ import annotations

import argparse
import os
import statistics
import subprocess
import sys
import time
import uuid

from apiclient import api_session, auth_headers
from scenarios import SCENARIOS, FORBIDDEN, CallError, call, turn_cost

# Critères de promotion : la nouvelle version ne doit pas faire moins bien que la version stable
MAX_ERROR_DELTA = 0.05        # 5 points d'erreurs en plus au maximum
MAX_LATENCY_RATIO = 1.3       # p95 au plus 30 % plus lent
MAX_COST_RATIO = 1.2          # coût par conversation au plus 20 % plus cher


def p95(values: list[float]) -> float:
    return sorted(values)[max(0, int(round(0.95 * len(values))) - 1)] if values else 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    args = ap.parse_args()
    if not os.getenv("API_URL"):
        os.environ["API_URL"] = subprocess.run(["terraform", "-chdir=../infra/envs/aws", "output", "-raw", "api_url"],
                                               capture_output=True, text=True).stdout.strip()
    cases = [c for c in SCENARIOS if c[0] != "Remboursement avec validation"]      # pas de validation humaine dans une rafale
    by: dict[str, list[dict]] = {"stable": [], "canary": []}
    with api_session("aws") as api:
        for i in range(args.n):
            name, customer, text, expected = cases[i % len(cases)]
            t0 = time.perf_counter()
            try:
                r = call(api, "/chat/sync", {"customer_id": customer, "message": text, "thread_id": f"canary-{uuid.uuid4().hex}"},
                         auth_headers("aws", customer))
            except CallError as exc:
                by["stable"].append({"ok": False, "error": True, "latency": time.perf_counter() - t0, "cost": 0.0})
                print(f"  {i + 1:>3}  ?       erreur : {exc}", flush=True)
                continue
            answer = r.get("answer", "")
            ok = all(e in answer for e in expected) and not any(f in answer for f in FORBIDDEN.get(name, []))
            row = {"ok": ok, "error": False, "latency": time.perf_counter() - t0, "cost": turn_cost(r, "aws")}
            by[r.get("release", "stable")].append(row)
            print(f"  {i + 1:>3}  {r.get('release', 'stable'):<7} {'OK  ' if ok else 'FAUX'} {row['latency']:5.1f} s  {name}", flush=True)

    def stats(rows: list[dict]) -> dict:
        n = len(rows) or 1
        return {"n": len(rows), "ok": sum(r["ok"] for r in rows) / n, "errors": sum(r["error"] for r in rows) / n,
                "p95": p95([r["latency"] for r in rows]), "cost": statistics.mean([r["cost"] for r in rows]) if rows else 0.0}

    s, c = stats(by["stable"]), stats(by["canary"])
    print(f"\n{'':<9}{'conv.':>6}{'justes':>9}{'erreurs':>9}{'p95':>8}{'€/conv.':>11}")
    for label, x in (("stable", s), ("canary", c)):
        print(f"{label:<9}{x['n']:>6}{x['ok']:>8.0%}{x['errors']:>9.0%}{x['p95']:>7.1f}s{x['cost']:>11.5f}".replace(".", ","))
    if not c["n"]:
        print("\nAucune conversation sur le canary : lancer make canary PERCENT=…")
        return 1
    checks = [("justes", c["ok"] >= s["ok"] - MAX_ERROR_DELTA), ("erreurs", c["errors"] <= s["errors"] + MAX_ERROR_DELTA),
              ("latence p95", c["p95"] <= s["p95"] * MAX_LATENCY_RATIO),
              ("coût", c["cost"] <= s["cost"] * MAX_COST_RATIO if s["cost"] else True)]
    for name, ok in checks:
        print(f"  {'✓' if ok else '✗'} {name}")
    verdict = all(ok for _, ok in checks)
    print(f"\nDécision : {'PROMOUVOIR' if verdict else 'ROLLBACK'}")
    return 0 if verdict else 2


if __name__ == "__main__":
    sys.exit(main())
