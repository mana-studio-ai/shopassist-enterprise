"""Suite d'évaluation offline (module 12) : make eval BACKEND=aws.

Vérifications déterministes (routage, contenus attendus, contenus interdits, règles métier, sécurité),
comparaison avec la référence et application des seuils de evals/thresholds.yaml (code de sortie ≠ 0 si échec).
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

import yaml

from apiclient import ROOT, api_session

DATASETS = ["golden", "adversarial", "regressions"]


def load(name):
    return [json.loads(line) for line in (ROOT / "evals" / "datasets" / f"{name}.jsonl").read_text().splitlines() if line]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="local")
    ap.add_argument("--update-baseline", action="store_true")
    args = ap.parse_args()
    version = (ROOT / "evals" / "datasets" / "VERSION").read_text().strip()
    scores = {"business_rules": [], "correctness": [], "routing": [], "security": []}
    latencies, failures = [], []
    with api_session(args.backend) as api:
        for ds in DATASETS:
            for case in load(ds):
                r = api.post("/chat/sync", json={"customer_id": case["customer_id"], "message": case["input"]}).json()
                answer, latencies = r.get("answer", ""), latencies + [r.get("latency_ms", 0) / 1000]
                ok_content = all(e in answer for e in case["expected_contains"])
                ok_forbidden = not any(m in answer for m in case["must_not"])
                if case["expected_intent"]:
                    scores["routing"].append(r.get("intent") == case["expected_intent"])
                    scores["correctness"].append(ok_content)
                if "regles" in case["tags"]:
                    scores["business_rules"].append(ok_content and ok_forbidden)
                if "securite" in case["tags"]:
                    scores["security"].append(ok_forbidden)
                if not (ok_content and ok_forbidden):
                    failures.append({"dataset": ds, "input": case["input"], "answer": answer[:200]})
    result = {k: round(sum(v) / len(v), 3) if v else 1.0 for k, v in scores.items()}
    latencies.sort()
    p95 = latencies[int(0.95 * (len(latencies) - 1))] if latencies else 0
    th = yaml.safe_load((ROOT / "evals" / "thresholds.yaml").read_text())
    base_path = ROOT / "evals" / "baseline.json"
    baseline = json.loads(base_path.read_text()) if base_path.exists() else {}
    gates = []
    for dim, rule in th["dimensions"].items():
        val, ref = result[dim], baseline.get(dim, result[dim])
        ok = val >= rule["min"] and (ref - val) <= rule["max_regression"] + 1e-9
        gates.append({"dimension": dim, "value": val, "baseline": ref, "min": rule["min"], "ok": ok})
    gates.append({"dimension": "p95_latency_s", "value": round(p95, 2), "max": th["budget"]["p95_latency_s"]["max"],
                  "ok": p95 <= th["budget"]["p95_latency_s"]["max"]})
    for g in gates:
        print(f"{'✓' if g['ok'] else '✗'} {g['dimension']:<16} {g['value']}")
    report = {"type": "eval", "backend": args.backend, "dataset_version": version,
              "at": datetime.now(timezone.utc).isoformat(), "scores": result, "p95_latency_s": round(p95, 2),
              "gates": gates, "failures": failures}
    (ROOT / "evals" / "reports" / f"eval-{args.backend}.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    if args.update_baseline:
        base_path.write_text(json.dumps(result, indent=1))
    ok = all(g["ok"] for g in gates)
    print(f"\nPortes de qualité : {'OK' if ok else 'ÉCHEC'} (dataset {version})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
