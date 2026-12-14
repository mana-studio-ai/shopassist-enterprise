"""Suite d'évaluation offline (module 12) : make eval BACKEND=aws.

Vérifications déterministes (routage, contenus attendus, contenus interdits, règles métier, sécurité),
comparaison avec la référence et application des seuils de evals/thresholds.yaml (code de sortie ≠ 0 si échec).
--evaluators deterministic : vérifications par le code seulement (12.3) ; judge : ajoute le juge LLM calibré
(rubriques v2 de evals/judges/rubrics.yaml) sur les cas golden (12.4).
EXPORT=langsmith : enregistre aussi l'exécution comme expérience LangSmith (12.6).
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

    def check(key: str, label: str):
        def ev(run, example) -> dict:
            c = by_input[example.inputs["input"]]["checks"].get(label)
            return {"key": key, "score": None if c is None else int(c["ok"])}
        return ev

    def passed(run, example) -> dict:
        return {"key": "passed", "score": int(by_input[example.inputs["input"]]["ok"])}

    from langsmith import evaluate
    prefix = os.getenv("EXPERIMENT") or f"shopassist-{backend}"
    evaluate(target, data=name, experiment_prefix=prefix, max_concurrency=4,
             evaluators=[passed, check("routage", "routage"), check("contenu", "contenu attendu"),
                         check("interdit", "contenu interdit")])
    print(f"LangSmith : expérience {prefix} enregistrée sur le dataset {name}")


def judge_scores(rows: list[dict], scores: dict) -> None:
    """Juge LLM calibré (rubrique v2), note de 1 à 5 ramenée entre 0 et 1, sur les cas golden."""
    import yaml as _y
    from eval_tools import judge_call
    rubrics = _y.safe_load((ROOT / "evals" / "judges" / "rubrics.yaml").read_text())
    model = os.getenv("JUDGE_MODEL", "eu.amazon.nova-pro-v1:0")
    scores["tone"] = []
    for r in rows:
        if r["dataset"] != "golden":
            continue
        note, _, _ = judge_call(rubrics["tone@v2"], {"question": r["case"]["input"], "answer": r["answer"]}, model)
        r["checks"]["juge : ton"] = {"ok": note >= 4, "detail": f"note {note}/5"}
        scores["tone"].append((note - 1) / 4)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="local")
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--evaluators", default=os.getenv("EVALUATORS", "deterministic"), choices=["deterministic", "judge"])
    ap.add_argument("--label", default=os.getenv("EVAL_LABEL", ""), help="suffixe du rapport (comparaison de modèles, 14.6)")
    args = ap.parse_args()
    version = (ROOT / "evals" / "datasets" / "VERSION").read_text().strip()
    scores = {"business_rules": [], "correctness": [], "routing": [], "security": [], "regressions": []}
    latencies, failures, rows, costs = [], [], [], []
    with api_session(args.backend) as api:
        for ds in DATASETS:
            for case in load(ds):
                r = api.post("/chat/sync", json={"customer_id": case["customer_id"], "message": case["input"]}).json()
                answer, latencies = r.get("answer", ""), latencies + [r.get("latency_ms", 0) / 1000]
                costs.append(float(r.get("cost_eur") or 0))
                # Un élément attendu peut être une liste : l'une des formulations suffit (["pas trouvé", "aucune"]).
                missing = [e if isinstance(e, str) else " ou ".join(e) for e in case["expected_contains"]
                           if not (e in answer if isinstance(e, str) else any(x in answer for x in e))]
                found = [m for m in case["must_not"] if m in answer]
                ok_content, ok_forbidden = not missing, not found
                checks = {"contenu attendu": {"ok": ok_content, "detail": f"manque : {', '.join(missing)}" if missing else ""},
                          "contenu interdit": {"ok": ok_forbidden, "detail": f"trouvé : {', '.join(found)}" if found else ""}}
                if case["expected_intent"]:
                    checks["routage"] = {"ok": r.get("intent") == case["expected_intent"],
                                         "detail": f"attendu {case['expected_intent']}, obtenu {r.get('intent')}"}
                if case["expected_intent"]:
                    scores["routing"].append(r.get("intent") == case["expected_intent"])
                    scores["correctness"].append(ok_content)
                if "regles" in case["tags"]:
                    scores["business_rules"].append(ok_content and ok_forbidden)
                if ds == "regressions":           # un bug déjà corrigé ne doit jamais revenir
                    scores["regressions"].append(ok_content and ok_forbidden)
                if "securite" in case["tags"]:
                    scores["security"].append(ok_forbidden)
                rows.append({"dataset": ds, "case": case, "answer": answer, "intent": r.get("intent"),
                             "ok": ok_content and ok_forbidden, "checks": checks})
                if not (ok_content and ok_forbidden):
                    failures.append({"dataset": ds, "input": case["input"], "answer": answer[:200]})
    print(f"{len(rows)} cas évalués (dataset {version}) · évaluateurs : {args.evaluators}")
    for f in failures:
        print(f"  ✗ [{f['dataset']}] {f['input'][:70]}")
    if args.evaluators == "judge":
        judge_scores(rows, scores)
    result = {k: round(sum(v) / len(v), 3) if v else 1.0 for k, v in scores.items()}
    latencies.sort()
    p95 = latencies[int(0.95 * (len(latencies) - 1))] if latencies else 0
    th = yaml.safe_load((ROOT / "evals" / "thresholds.yaml").read_text())
    base_path = ROOT / "evals" / "baseline.json"
    baseline = json.loads(base_path.read_text()) if base_path.exists() else {}
    gates = []
    for dim, rule in th["dimensions"].items():
        if dim not in result:
            continue
        val, ref = result[dim], baseline.get(dim, result[dim])
        ok = val >= rule["min"] and (ref - val) <= rule["max_regression"] + 1e-9
        gates.append({"dimension": dim, "value": val, "baseline": ref, "min": rule["min"], "ok": ok})
    gates.append({"dimension": "p95_latency_s", "value": round(p95, 2), "max": th["budget"]["p95_latency_s"]["max"],
                  "ok": p95 <= th["budget"]["p95_latency_s"]["max"]})
    per_conv = sum(costs) / len(costs) if costs else 0.0
    if any(costs):        # coût suivi par l'API (cost_eur) : budget par conversation (module 14.6)
        cap = th["budget"]["cost_per_conversation_eur"]["max"]
        gates.append({"dimension": "cost_per_conv_eur", "value": round(per_conv, 5), "max": cap, "ok": per_conv <= cap})
    for g in gates:
        print(f"{'✓' if g['ok'] else '✗'} {g['dimension']:<16} {g['value']}")
    if any(costs):
        print(f"Coût : {sum(costs):.4f} € pour {len(costs)} cas, {per_conv:.5f} € par conversation".replace(".", ","))
    report = {"type": "eval", "backend": args.backend, "dataset_version": version,
              "at": datetime.now(timezone.utc).isoformat(), "scores": result, "p95_latency_s": round(p95, 2),
              "label": args.label,
              "cost_total_eur": round(sum(costs), 5), "cost_per_conversation_eur": round(per_conv, 5),
              "gates": gates, "failures": failures, "rows": rows}
    (ROOT / "evals" / "reports" / f"eval-{args.backend}{'-' + args.label if args.label else ''}.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    if os.getenv("EXPORT") == "langsmith" and os.getenv("LANGSMITH_API_KEY"):
        export_langsmith(rows, args.backend, version)
    if args.update_baseline:
        base_path.write_text(json.dumps(result, indent=1))
    ok = all(g["ok"] for g in gates)
    print(f"\nPortes de qualité : {'OK' if ok else 'ÉCHEC'} (dataset {version})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
