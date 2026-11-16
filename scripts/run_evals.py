"""Suite d'évaluation offline (module 12) : make eval BACKEND=aws.

Vérifications déterministes (routage, contenus attendus, contenus interdits, règles métier, sécurité),
comparaison avec la référence et application des seuils de evals/thresholds.yaml (code de sortie ≠ 0 si échec).
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone

import yaml

from apiclient import ROOT, api_session

DATASETS = ["golden", "adversarial", "regressions"]


def load(name):
    return [json.loads(line) for line in (ROOT / "evals" / "datasets" / f"{name}.jsonl").read_text().splitlines() if line]


def export_langsmith(rows: list[dict], backend: str, version: str) -> None:
    """Enregistre l'exécution comme expérience LangSmith (module 12.4) : une expérience par backend, même dataset."""
    try:
        from langsmith import Client
    except ImportError:
        print("LangSmith : installer le paquet langsmith dans api/.venv pour exporter (uv pip install langsmith)")
        return
    client = Client()
    name = f"shopassist-golden v{version}"
    if client.has_dataset(dataset_name=name):
        dataset = client.read_dataset(dataset_name=name)
    else:
        dataset = client.create_dataset(name, description="Jeux golden, adversarial et regressions de ShopAssist")
        client.create_examples(dataset_id=dataset.id,
                               inputs=[{"input": r["case"]["input"], "customer_id": r["case"]["customer_id"]} for r in rows],
                               outputs=[{"expected_contains": r["case"]["expected_contains"]} for r in rows])
    by_input = {r["case"]["input"]: r for r in rows}

    def target(inputs: dict) -> dict:
        r = by_input[inputs["input"]]
        return {"answer": r["answer"], "intent": r["intent"]}

    def passed(run, example) -> dict:
        return {"key": "passed", "score": int(by_input[example.inputs["input"]]["ok"])}

    from langsmith import evaluate
    evaluate(target, data=name, evaluators=[passed], experiment_prefix=f"shopassist-{backend}")
    print(f"LangSmith : expérience shopassist-{backend} enregistrée sur le dataset {name}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="local")
    ap.add_argument("--update-baseline", action="store_true")
    args = ap.parse_args()
    version = (ROOT / "evals" / "datasets" / "VERSION").read_text().strip()
    scores = {"business_rules": [], "correctness": [], "routing": [], "security": []}
    latencies, failures, rows = [], [], []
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
                rows.append({"dataset": ds, "case": case, "answer": answer, "intent": r.get("intent"),
                             "ok": ok_content and ok_forbidden})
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
    if os.getenv("LANGSMITH_API_KEY"):
        export_langsmith(rows, args.backend, version)
    if args.update_baseline:
        base_path.write_text(json.dumps(result, indent=1))
    ok = all(g["ok"] for g in gates)
    print(f"\nPortes de qualité : {'OK' if ok else 'ÉCHEC'} (dataset {version})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
