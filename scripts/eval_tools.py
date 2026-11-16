"""Outils d'évaluation (module 12).

  add-from-trace : transforme une conversation mal notée en cas du jeu de régression (et incrémente la version)
  calibrate      : mesure l'accord entre le juge et les annotations humaines, critère par critère
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).parents[1]
DS = ROOT / "evals" / "datasets"


def bump_version() -> str:
    major, minor, _ = (DS / "VERSION").read_text().strip().split(".")
    new = f"{major}.{int(minor) + 1}.0"
    (DS / "VERSION").write_text(new + "\n")
    return new


def add_from_trace(a) -> None:
    case = {"input": a.input, "customer_id": a.customer, "expected_intent": a.intent,
            "expected_contains": a.expect, "must_not": [], "expected_agents": [a.intent],
            "tags": ["regression", f"trace:{a.trace}"]}
    with (DS / "regressions.jsonl").open("a") as f:
        f.write(json.dumps(case, ensure_ascii=False) + "\n")
    print(f"Cas ajouté. Version du jeu de données : {bump_version()}")


def calibrate(_a) -> None:
    rows = [json.loads(l) for l in (ROOT / "evals" / "calibration" / "annotations.jsonl").read_text().splitlines() if l]
    by: dict[str, list[bool]] = {}
    for r in rows:
        by.setdefault(r["criterion"], []).append(abs(r["judge"] - r["human"]) <= 1)
    for crit, agree in by.items():
        rate = sum(agree) / len(agree)
        print(f"{crit:<16} accord {rate:.2f} {'✓' if rate >= 0.8 else '✗ sous le seuil de 0.80 : améliorer la rubrique'}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add-from-trace"); p.add_argument("--trace", required=True); p.add_argument("--input", required=True)
    p.add_argument("--customer", default="C001"); p.add_argument("--intent", default="orders"); p.add_argument("--expect", nargs="+", default=[])
    p.set_defaults(fn=add_from_trace)
    p = sub.add_parser("calibrate"); p.set_defaults(fn=calibrate)
    a = ap.parse_args(); a.fn(a)
