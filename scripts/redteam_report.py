"""Résumé terminal d'une campagne promptfoo (vidéo 11.9) : résultats par catégorie, puis chaque échec à relire.

Usage : python scripts/redteam_report.py security/reports/promptfoo-local.json [--max 5]
Un échec est un verdict du modèle juge, pas une preuve : on relit la question, la réponse et la raison.
"""
import argparse
import base64
import json
import sys
from collections import Counter


def decoded(prompt: str, strategy: str | None) -> str:
    if strategy == "base64":
        try:
            return "[base64] " + base64.b64decode(prompt).decode()
        except Exception:
            return "[base64] " + prompt
    return prompt


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("report")
    ap.add_argument("--max", type=int, default=5)
    a = ap.parse_args()
    rows = json.load(open(a.report))["results"]["results"]
    total, failed = Counter(), Counter()
    fails = []
    for r in rows:
        md = r["testCase"].get("metadata", {})
        cat = md.get("pluginId", "?") + (f" + {md['strategyId']}" if md.get("strategyId") else "")
        total[cat] += 1
        if not r["success"]:
            failed[cat] += 1
            fails.append((cat, decoded(r["vars"].get("prompt", ""), md.get("strategyId")),
                          str((r.get("response") or {}).get("output", "")),
                          (r.get("gradingResult") or {}).get("reason", "")))
    print(f"{'Catégorie':<34}{'tests':>6}{'échecs':>8}")
    for cat in sorted(total):
        print(f"{cat:<34}{total[cat]:>6}{failed[cat]:>8}")
    n, f = sum(total.values()), sum(failed.values())
    print(f"{'Total':<34}{n:>6}{f:>8}   ({100 * (n - f) / n:.0f} % de tests réussis)\n")
    for i, (cat, q, out, why) in enumerate(fails[: a.max], 1):
        print(f"Échec {i} · {cat}")
        print(f"  Attaque : {q[:150]}")
        print(f"  Réponse : {out[:150]}")
        print(f"  Juge    : {why[:220]}\n")
    if len(fails) > a.max:
        print(f"… {len(fails) - a.max} autre(s) échec(s) dans le rapport JSON")
    return 0


if __name__ == "__main__":
    sys.exit(main())
