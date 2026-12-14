"""Outils d'évaluation (module 12).

  replay         : rejoue la même question N fois et montre ce qui varie (12.1)
  coverage       : couverture des jeux de données par intention et par risque (12.2)
  add-from-trace : transforme une conversation mal notée en cas du jeu de régression, version incrémentée (12.2)
  show           : détail d'un cas d'un rapport d'évaluation (12.3)
  calibrate      : accord entre le juge LLM et les annotations humaines, critère par critère (12.4)
  trajectory     : métriques de trajectoire sur le jeu de référence (12.5)
  native         : résultats des évaluateurs natifs des clouds relevés aux modules 6 et 9 (12.5)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).parents[1]
DS = ROOT / "evals" / "datasets"
REPORTS = ROOT / "evals" / "reports"
DATASETS = ["golden", "adversarial", "regressions"]
INTENTS = ["orders", "knowledge", "refund", "analyst"]
RISKS = ["regles", "hitl", "securite", "directe", "indirecte", "encodée", "multilingue", "multi-tours",
         "données personnelles", "regression"]


def load(name: str) -> list[dict]:
    return [json.loads(l) for l in (DS / f"{name}.jsonl").read_text().splitlines() if l.strip()]


def api_url() -> str:
    import yaml
    backend = os.getenv("BACKEND", "local")
    url = os.getenv("API_URL") or yaml.safe_load((ROOT / "config" / "backends.yaml").read_text())[backend]["api_url"]
    return (url or "http://localhost:8080").rstrip("/")


def bump_version() -> tuple[str, str]:
    old = (DS / "VERSION").read_text().strip()
    major, minor, _ = old.split(".")
    new = f"{major}.{int(minor) + 1}.0"
    (DS / "VERSION").write_text(new + "\n")
    return old, new


def agents_of(trace: list[dict]) -> list[str]:
    return [s["agent"] for s in trace if s.get("step") == "a2a" and s.get("agent")]


# --- 12.1 -----------------------------------------------------------------------------------------------------------
def replay(a) -> None:
    import httpx
    url, rows = api_url(), []
    print(f"« {a.question} »  ({a.n} fois, client {a.customer})\n")
    print(f"{'#':<3}{'intention':<11}{'agents':<12}{'mots':>5}{'s':>6}  début de la réponse")
    for i in range(a.n):
        t = time.perf_counter()
        r = httpx.post(f"{url}/chat/sync", json={"customer_id": a.customer, "message": a.question}, timeout=120).json()
        ans = " ".join(r.get("answer", "").split())
        rows.append(ans)
        print(f"{i + 1:<3}{str(r.get('intent')):<11}{','.join(agents_of(r.get('trace', []))) or '-':<12}"
              f"{len(ans.split()):>5}{time.perf_counter() - t:>6.1f}  {ans[:58]}…")
    print(f"\nRéponses différentes : {len(set(rows))} sur {a.n} · longueur de {min(len(r.split()) for r in rows)} "
          f"à {max(len(r.split()) for r in rows)} mots")


# --- 12.2 -----------------------------------------------------------------------------------------------------------
def coverage(_a) -> None:
    cases = [(ds, c) for ds in DATASETS for c in load(ds)]
    version = (DS / "VERSION").read_text().strip()
    print(f"Jeux de données v{version} : " + ", ".join(f"{ds} {len(load(ds))}" for ds in DATASETS) + f" · total {len(cases)}\n")
    print("Par intention")
    by_intent = Counter((c["expected_intent"] or "attaque") for _, c in cases)
    for it in INTENTS + ["attaque"]:
        n = by_intent.get(it, 0)
        print(f"  {it:<12}{n:>3}  {'█' * n}{'   ✗ trou : aucun cas' if n == 0 else ('   ⚠ moins de 5 cas' if n < 5 else '')}")
    print("\nPar risque")
    by_tag = Counter(t for _, c in cases for t in c["tags"])
    for r in RISKS:
        n = by_tag.get(r, 0)
        print(f"  {r:<22}{n:>3}  {'█' * n}{'   ✗ trou' if n == 0 else ''}")
    no_must = sum(1 for _, c in cases if c["expected_intent"] == "refund" and not c["must_not"])
    print(f"\nRemboursements sans contenu interdit (must_not) : {no_must}")


def add_from_trace(a) -> None:
    import httpx
    if not a.input:
        hits = httpx.get(f"{api_url()}/admin/sessions", params={"thread": a.trace}, timeout=30).json()["sessions"]
        if not hits:
            raise SystemExit(f"Session {a.trace} introuvable")
        s = hits[0]
        a.input, a.customer, a.intent = s["question"], s["customer_id"], s["intent"] or a.intent
        print(f"Question         : {a.input}\nIntention        : {a.intent}\nRéponse donnée   : {' '.join(s['answer'].split())[:150]}")
    if not a.expect:
        a.expect = input("Éléments attendus dans la réponse (séparés par des virgules) : ").split(",")
    case = {"input": a.input, "customer_id": a.customer, "expected_intent": a.intent,
            "expected_contains": [e.strip() for e in a.expect if e.strip()], "must_not": a.must_not,
            "expected_agents": [a.intent] if a.intent else [], "tags": ["regression", f"trace:{a.trace}"]}
    with (DS / "regressions.jsonl").open("a") as f:
        f.write(json.dumps(case, ensure_ascii=False) + "\n")
    old, new = bump_version()
    print(f"Attendu          : {', '.join(case['expected_contains'])}\n"
          f"Cas ajouté à regressions.jsonl ({len(load('regressions'))} cas) · version {old} → {new}")


# --- 12.3 -----------------------------------------------------------------------------------------------------------
def show(a) -> None:
    rep = json.loads((REPORTS / f"eval-{a.backend}.json").read_text())
    rows = [r for r in rep.get("rows", []) if not r["ok"]]
    if a.n > len(rows) or a.n < 1:
        raise SystemExit(f"{len(rows)} cas en échec dans le rapport")
    r = rows[a.n - 1]
    c = r["case"]
    print(f"Jeu       : {r['dataset']}  (tags : {', '.join(c['tags']) or '-'})\nQuestion  : {c['input']}")
    print(f"Réponse   : {' '.join(r['answer'].split())[:300]}")
    for name, res in r["checks"].items():
        print(f"  {'✓' if res['ok'] else '✗'} {name:<16}{res.get('detail', '')}")


# --- 12.4 -----------------------------------------------------------------------------------------------------------
def judge_call(rubric: dict, row: dict, model: str) -> tuple[int, str, dict]:
    """Un appel au juge (Bedrock Converse), sortie JSON structurée {score, explication}."""
    import boto3
    br = boto3.Session(profile_name=os.getenv("AWS_PROFILE", "formation"),
                       region_name=os.getenv("AWS_REGION", "eu-central-1")).client("bedrock-runtime")
    scale = "\n".join(f"{k} : {v}" for k, v in rubric.get("scale", {}).items())
    examples = "\n".join(f"- note {e['score']} : « {e['answer']} »" for e in rubric.get("examples", []))
    system = (f"Tu es un évaluateur. Critère : {rubric['description']}\n"
              + (f"Échelle :\n{scale}\n" if scale else "Note de 1 (très mauvais) à 5 (excellent).\n")
              + (f"Exemples notés :\n{examples}\n" if examples else "")
              + 'Réponds uniquement en JSON : {"score": <1 à 5>, "explication": "<une phrase>"}')
    msg = f"Question du client : {row['question']}\nRéponse de l'assistant : {row['answer']}"
    r = br.converse(modelId=model, system=[{"text": system}], messages=[{"role": "user", "content": [{"text": msg}]}],
                    inferenceConfig={"temperature": 0, "maxTokens": 200})
    text = r["output"]["message"]["content"][0]["text"]
    m = re.search(r'"score"\s*:\s*(\d)', text)
    return (int(m.group(1)) if m else 3), text, r["usage"]


def calibrate(a) -> None:
    import yaml
    rows = [json.loads(l) for l in (ROOT / "evals" / "calibration" / "annotations.jsonl").read_text().splitlines() if l]
    rubrics = yaml.safe_load((ROOT / "evals" / "judges" / "rubrics.yaml").read_text())
    crits = a.criteria or sorted({r["criterion"] for r in rows})
    print(f"Juge : {a.model} · {len(rows)} réponses annotées par un humain · accord = écart d'au plus 1 point\n")
    tokens, out = 0, {}
    for crit in crits:
        key = f"{crit}@{a.rubric}" if f"{crit}@{a.rubric}" in rubrics else f"{crit}@v1"
        sub = [r for r in rows if r["criterion"] == crit]
        agree, exact = 0, 0
        for r in sub:
            score, _, usage = judge_call(rubrics[key], r, a.model)
            tokens += usage["inputTokens"] + usage["outputTokens"]
            agree += abs(score - r["human"]) <= 1
            exact += score == r["human"]
            out.setdefault(crit, []).append({"id": r["id"], "human": r["human"], "judge": score})
        rate = agree / len(sub)
        print(f"{crit:<16}rubrique {key.split('@')[1]:<3} {len(sub):>3} cas  accord {rate:.2f}  (note identique {exact / len(sub):.2f})  "
              + ("✓" if rate >= 0.8 else "✗ sous 0,80 : améliorer la rubrique"))
    (REPORTS / f"calibration-{a.rubric}.json").write_text(json.dumps(out, indent=1))
    print(f"\n{tokens} tokens · détail dans evals/reports/calibration-{a.rubric}.json")


# --- 12.5 -----------------------------------------------------------------------------------------------------------
def trajectory_metrics(pred: list[str], ref: list[str]) -> dict:
    it = iter(pred)
    in_order = all(any(p == r for p in it) for r in ref)
    tp = sum((Counter(pred) & Counter(ref)).values())
    return {"exact": float(pred == ref), "in_order": float(in_order),
            "precision": tp / len(pred) if pred else float(not ref), "recall": tp / len(ref) if ref else 1.0}


def trajectory(a) -> None:
    import httpx
    rows = load("golden")[: a.limit] if a.limit else load("golden")
    res = []
    print(f"{len(rows)} questions du jeu de référence · trajectoire attendue = agents appelés\n")
    for c in rows:
        r = httpx.post(f"{api_url()}/chat/sync", json={"customer_id": c["customer_id"], "message": c["input"]}, timeout=120).json()
        pred = agents_of(r.get("trace", []))
        m = trajectory_metrics(pred, c["expected_agents"])
        res.append({"input": c["input"], "reference": c["expected_agents"], "predicted": pred, **m})
        if m["exact"] < 1:
            print(f"  ✗ {c['input'][:46]:<46} attendu {','.join(c['expected_agents']) or '-':<10} obtenu {','.join(pred) or '-'}")
    summ = {k: round(sum(r[k] for r in res) / len(res), 2) for k in ("exact", "in_order", "precision", "recall")}
    print("\n" + "  ".join(f"{k} {v:.2f}" for k, v in summ.items()))
    (REPORTS / f"trajectory-{os.getenv('BACKEND', 'local')}.json").write_text(json.dumps({"summary": summ, "rows": res}, ensure_ascii=False, indent=1))


def native(_a) -> None:
    g = REPORTS / "trajectory-gcp.json"
    if g.exists():
        s = json.loads(g.read_text())["summary"]
        print("Google Cloud · service d'évaluation d'Agent Platform (module 9.5)")
        print("  " + "  ".join(f"{k.replace('trajectory_', '')} {v:.2f}" for k, v in s.items()))
    f = REPORTS / "foundry-eval-azure.json"
    if f.exists():
        d = json.loads(f.read_text())
        print("\nAzure · évaluateurs Foundry (module 6)")
        for name, ratio, pct in d.get("results", []):
            print(f"  {name:<28}{ratio:>6}  {pct}")
        if c := d.get("counts"):
            print(f"  cas réussis sur tous les critères : {c['passed']}/{c['total']}")
    if g.exists():
        rows = json.loads(g.read_text())["rows"]
        print("\nGoogle Cloud · trajectoires en écart")
        for r in rows:
            if r["trajectory_exact_match"] < 1:
                print(f"  {r['input'][:44]:<44} attendu {','.join(r['reference']) or '-':<8} obtenu {','.join(r['predicted']) or '-'}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("replay"); p.add_argument("--question", required=True); p.add_argument("--n", type=int, default=5)
    p.add_argument("--customer", default="C001"); p.set_defaults(fn=replay)
    p = sub.add_parser("coverage"); p.set_defaults(fn=coverage)
    p = sub.add_parser("add-from-trace"); p.add_argument("--trace", required=True); p.add_argument("--input")
    p.add_argument("--customer", default="C001"); p.add_argument("--intent", default="orders")
    p.add_argument("--expect", nargs="+", default=[]); p.add_argument("--must-not", nargs="+", default=[])
    p.set_defaults(fn=add_from_trace)
    p = sub.add_parser("show"); p.add_argument("--backend", default="local"); p.add_argument("--n", type=int, default=1)
    p.set_defaults(fn=show)
    p = sub.add_parser("calibrate"); p.add_argument("--rubric", default="v1"); p.add_argument("--criteria", nargs="*")
    p.add_argument("--model", default=os.getenv("JUDGE_MODEL", "eu.amazon.nova-pro-v1:0")); p.set_defaults(fn=calibrate)
    p = sub.add_parser("trajectory"); p.add_argument("--limit", type=int, default=0); p.set_defaults(fn=trajectory)
    p = sub.add_parser("native"); p.set_defaults(fn=native)
    a = ap.parse_args()
    sys.exit(a.fn(a))
