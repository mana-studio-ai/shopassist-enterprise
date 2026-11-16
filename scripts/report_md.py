"""Rapport d'évaluation en Markdown pour les artefacts de la CI : python scripts/report_md.py evals/reports"""
import json
import sys
from pathlib import Path

for p in sorted(Path(sys.argv[1]).glob("*.json")):
    r = json.loads(p.read_text())
    print(f"## {p.stem}\n")
    scores = r.get("scores") or r.get("summary") or {}
    if isinstance(scores, dict) and scores:
        print("| Dimension | Score |\n|---|---|")
        for k, v in scores.items():
            print(f"| {k} | {v} |")
    gates = r.get("gates") or []
    if gates:
        print("\n**Portes de qualité** : " + ", ".join(f"{g['dimension']} {'✅' if g['ok'] else '❌'}" for g in gates))
    print()
