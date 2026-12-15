"""FinOps des LLM (module 14) : des chiffres réels, lus dans la facture des clouds et mesurés sur Bedrock.

  bill       : coût par service sur la période, lu dans AWS Cost Explorer et Azure Cost Management (14.1)
  prices     : grille tarifaire d'un modèle Bedrock (à la demande, cache, batch, flex, priorité), API AWS Pricing (14.4)
  reconcile  : tokens tracés (spans AgentCore) contre tokens facturés (Cost Explorer), par modèle, pour un jour (14.2)
  bench      : les leviers de réduction mesurés sur Bedrock, avec un contrôle de qualité (14.4)
  quotas     : quotas de débit des modèles sur les trois clouds (14.5)
  breakeven  : à la demande ou débit provisionné : point d'équilibre (14.5)
  spike      : rafale de rapports analyste pour déclencher l'alerte de coût
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import subprocess
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
PRICES = yaml.safe_load((ROOT / "config" / "prices.yaml").read_text())
REGION = os.getenv("AWS_REGION", "eu-central-1")
PROFILE = os.getenv("AWS_PROFILE", "formation")
GCP_PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "")
USD_EUR = float(PRICES.get("usd_eur", 0.86))

# Types d'usage Bedrock (Cost Explorer) → identifiant de modèle (spans OpenTelemetry)
USAGE_MODELS = {"Nova2.0Lite": "eu.amazon.nova-2-lite-v1:0", "NovaMicro": "eu.amazon.nova-micro-v1:0",
                "NovaPro": "eu.amazon.nova-pro-v1:0", "NovaLite": "eu.amazon.nova-lite-v1:0"}
PRICING_PREFIX = {"nova-2-lite": "Nova2.0Lite", "nova-micro": "NovaMicro", "nova-pro": "NovaPro", "nova-lite": "NovaLite"}


def _session():
    import boto3
    return boto3.Session(profile_name=PROFILE, region_name=REGION)


def _eur(usd: float) -> float:
    return usd * USD_EUR


# --- 14.1 La facture ---------------------------------------------------------------------------------------------------

def bill(a) -> None:
    since = a.since or dt.date.today().replace(day=1).isoformat()
    until = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    print(f"Coût par service du {since} au {dt.date.today().isoformat()} (facturation : 24 à 48 h de décalage)\n")
    ce = _session().client("ce", region_name="us-east-1")
    r = ce.get_cost_and_usage(TimePeriod={"Start": since, "End": until}, Granularity="MONTHLY",
                              Metrics=["UnblendedCost"], GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}])
    aws: dict[str, float] = {}
    for period in r["ResultsByTime"]:
        for g in period["Groups"]:
            aws[g["Keys"][0]] = aws.get(g["Keys"][0], 0) + float(g["Metrics"]["UnblendedCost"]["Amount"])
    _table("AWS", {k: _eur(v) for k, v in aws.items()}, a.top)
    try:
        sub = subprocess.run(["az", "account", "show", "--query", "id", "-o", "tsv"], capture_output=True, text=True,
                             check=True).stdout.strip()
        body = {"type": "ActualCost", "timeframe": "Custom", "timePeriod": {"from": since, "to": dt.date.today().isoformat()},
                "dataset": {"granularity": "None", "aggregation": {"c": {"name": "Cost", "function": "Sum"}},
                            "grouping": [{"type": "Dimension", "name": "ServiceName"}]}}
        cmd = ["az", "rest", "--method", "post", "--url",
               f"https://management.azure.com/subscriptions/{sub}/providers/Microsoft.CostManagement/query"
               "?api-version=2023-11-01", "--body", json.dumps(body), "--query", "properties.rows", "-o", "json"]
        for attempt in range(4):          # Cost Management limite le débit des requêtes (429) : on réessaie
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode == 0 or "429" not in r.stderr or attempt == 3:
                break
            time.sleep(15 * (attempt + 1))
        r.check_returncode()
        out = r.stdout
        _table("Azure", {row[1]: float(row[0]) for row in json.loads(out)}, a.top)
    except subprocess.CalledProcessError as exc:
        print(f"Azure : Cost Management indisponible ({(exc.stderr or '').strip().splitlines()[-1:] or 'az login ?'})\n")
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        print(f"Azure : Cost Management indisponible ({type(exc).__name__})\n")
    print("Google Cloud : pas d'API de coûts sans export de facturation vers BigQuery.")
    print("  → console : Billing > Reports, groupé par service (ou : export BigQuery, puis requête SQL)")


def _table(cloud: str, costs: dict[str, float], top: int) -> None:
    rows = sorted(((k, v) for k, v in costs.items() if v >= 0.005), key=lambda kv: -kv[1])
    total = sum(v for _, v in rows)
    print(f"{cloud} · total {total:.2f} €".replace(".", ","))
    for name, v in rows[:top]:
        bar = "█" * max(1, round(v / total * 30)) if total else ""
        print(f"  {name[:34]:<34} {v:>7.2f} € {v / total * 100:>4.0f} %  {bar}".replace(".", ","))
    if len(rows) > top:
        rest = sum(v for _, v in rows[top:])
        print(f"  {'autres (' + str(len(rows) - top) + ' services)':<34} {rest:>7.2f} €".replace(".", ","))
    print()


# --- 14.4 La grille tarifaire --------------------------------------------------------------------------------------------

def _price_list(prefix: str) -> dict[str, float]:
    """Prix en USD par million de tokens, par type d'usage, pour un modèle Nova dans la région."""
    pricing = _session().client("pricing", region_name="us-east-1")
    out: dict[str, float] = {}
    for page in pricing.get_paginator("get_products").paginate(
            ServiceCode="AmazonBedrock", Filters=[{"Type": "TERM_MATCH", "Field": "regionCode", "Value": REGION}]):
        for item in page["PriceList"]:
            d = json.loads(item)
            ut = d["product"]["attributes"].get("usagetype", "")
            if not ut.startswith(f"EUC1-{prefix}-") or "cross-region" in ut:
                continue
            for term in d["terms"].get("OnDemand", {}).values():
                for pd in term["priceDimensions"].values():
                    out[ut.split(f"{prefix}-", 1)[1]] = float(pd["pricePerUnit"]["USD"]) * 1000
    return out


def prices(a) -> None:
    prefix = PRICING_PREFIX[a.model]
    p = _price_list(prefix)
    inp = p.get("input-tokens")
    print(f"{a.model} · {REGION} · USD par million de tokens (API AWS Pricing, {dt.date.today():%d/%m/%Y})\n")
    print(f"{'Mode':<26}{'Entrée':>9}{'Sortie':>9}  {'vs à la demande':>15}")
    rows = [("À la demande", "input-tokens", "output-tokens"), ("Lecture du cache", "cache-read-input-token-count", None),
            ("Lots (batch)", "input-tokens-batch", "output-tokens-batch"), ("Flex", "input-tokens-flex", "output-tokens-flex"),
            ("Priorité", "input-tokens-priority", "output-tokens-priority")]
    for label, i, o in rows:
        if i not in p:
            continue
        ratio = f"{p[i] / inp * 100:.0f} %" if inp else ""
        print(f"{label:<26}{p[i]:>9.3f}{(p.get(o) if o else float('nan')):>9.3f}  {ratio:>15}".replace("nan", "  —")
              .replace(".", ","))


# --- 14.2 Réconciliation ------------------------------------------------------------------------------------------------

def _insights(query: str, start: int, end: int) -> list[dict]:
    logs = _session().client("logs")
    qid = logs.start_query(logGroupNames=["aws/spans"], startTime=start, endTime=end, queryString=query, limit=1000)["queryId"]
    while True:
        r = logs.get_query_results(queryId=qid)
        if r["status"] in ("Complete", "Failed", "Cancelled", "Timeout"):
            return [{f["field"]: f["value"] for f in row} for row in r.get("results", [])]
        time.sleep(1)


def traced_tokens(day: dt.date) -> dict[str, list[int]]:
    """Tokens par modèle vus dans les traces AgentCore d'un jour, sans double comptage.

    Un appel de modèle apparaît plusieurs fois dans une trace : span `chat`, span `invoke_agent` de l'agent, et span
    `invoke_agent` de l'orchestrateur qui recopie l'usage de l'agent distant. On garde les spans `invoke_agent` des agents
    (leur total) et les spans `chat` de l'orchestrateur (le routeur) : chaque token n'est compté qu'une fois.
    """
    start = int(dt.datetime.combine(day, dt.time(), dt.timezone.utc).timestamp())
    rows = _insights("filter ispresent(attributes.gen_ai.usage.input_tokens) "
                     "| stats sum(attributes.gen_ai.usage.input_tokens) as tin, sum(attributes.gen_ai.usage.output_tokens) as tout "
                     "by attributes.gen_ai.operation.name as op, resource.attributes.service.name as svc, "
                     "attributes.gen_ai.request.model as model", start, start + 86400)
    out: dict[str, list[int]] = {}
    for r in rows:
        orchestrator = "orchestrator" in (r.get("svc") or "")
        if (r.get("op") == "chat" and orchestrator) or (r.get("op") == "invoke_agent" and not orchestrator):
            model = (r.get("model") or "").replace("bedrock/converse/", "")
            t = out.setdefault(model, [0, 0])
            t[0] += int(float(r.get("tin") or 0))
            t[1] += int(float(r.get("tout") or 0))
    return out


def billed_usage(day: dt.date) -> tuple[dict[str, dict], dict[str, float]]:
    ce = _session().client("ce", region_name="us-east-1")
    r = ce.get_cost_and_usage(TimePeriod={"Start": day.isoformat(), "End": (day + dt.timedelta(days=1)).isoformat()},
                              Granularity="DAILY", Metrics=["UnblendedCost", "UsageQuantity"],
                              Filter={"Dimensions": {"Key": "SERVICE", "Values": ["Amazon Bedrock"]}},
                              GroupBy=[{"Type": "DIMENSION", "Key": "USAGE_TYPE"}])
    models: dict[str, dict] = {}
    other: dict[str, float] = {}
    for g in r["ResultsByTime"][0]["Groups"]:
        ut, cost = g["Keys"][0], float(g["Metrics"]["UnblendedCost"]["Amount"])
        qty = float(g["Metrics"]["UsageQuantity"]["Amount"]) * 1000       # Cost Explorer compte en milliers de tokens
        kind = ut.split("-", 1)[1] if "-" in ut else ut
        prefix = next((p for p in USAGE_MODELS if kind.startswith(p + "-")), None)
        if prefix and "tokens" in kind:
            m = models.setdefault(USAGE_MODELS[prefix], {"in": 0, "out": 0, "cost": 0.0})
            m["out" if "output" in kind else "in"] += round(qty)
            m["cost"] += cost
        elif cost >= 0.00005:
            label = "Garde-fous (Guardrails)" if kind.startswith("Guardrail") else kind
            other[label] = other.get(label, 0) + cost
    return models, other


def reconcile(a) -> None:
    day = dt.date.fromisoformat(a.day) if a.day else dt.date.today() - dt.timedelta(days=2)
    traced, (billed, other) = traced_tokens(day), billed_usage(day)
    print(f"Bedrock · {day:%d/%m/%Y} · tokens tracés (spans AgentCore) contre tokens facturés (Cost Explorer)\n")
    print(f"{'Modèle':<28}{'Tracés':>10}{'Facturés':>10}{'Écart':>8}{'Facturé €':>11}")
    traced_cost = billed_cost = 0.0
    for model in sorted(set(traced) | set(billed)):
        t = sum(traced.get(model, [0, 0]))
        b = billed.get(model, {"in": 0, "out": 0, "cost": 0.0})
        bt = b["in"] + b["out"]
        gap = f"{(bt - t) / bt * 100:.0f} %" if bt else "—"
        billed_cost += _eur(b["cost"])
        print(f"{model.replace('eu.amazon.', ''):<28}{t:>10,}{bt:>10,}{gap:>8}{_eur(b['cost']):>10.4f} €".replace(",", " ")
              .replace(".", ","))
    for label, cost in sorted(other.items(), key=lambda kv: -kv[1]):
        billed_cost += _eur(cost)
        print(f"{label:<28}{'—':>10}{'—':>10}{'':>8}{_eur(cost):>10.4f} €".replace(".", ","))
    print(f"\nFacturé ce jour-là sur Bedrock : {billed_cost:.4f} €".replace(".", ","))
    missing = {m: b for m, b in billed.items() if m not in traced}
    if missing:
        print("Hors traces : " + ", ".join(m.replace("eu.amazon.", "") for m in missing)
              + " (appels faits hors des runtimes : poste local, évaluations, juge LLM)")


# --- 14.4 Les leviers, mesurés -------------------------------------------------------------------------------------------

BENCH_PARAPHRASES = [
    {"input": "J'ai combien de temps pour renvoyer un article ?", "expected_contains": ["30 jours"]},
    {"input": "La garantie dure combien de temps ?", "expected_contains": ["2 ans"]},
    {"input": "Quel est le prix de la livraison express ?", "expected_contains": ["9,90"]},
    {"input": "Le service client est ouvert à quelle heure ?", "expected_contains": ["9 h"]},
    {"input": "Combien coûte l'abonnement premium par an ?", "expected_contains": ["29"]},
    # Le trafic réel répète les mêmes questions, à la ponctuation près
    {"input": "combien de jours pour retourner un produit", "expected_contains": ["30 jours"]},
    {"input": "Quelle est la durée de la garantie", "expected_contains": ["2 ans"]},
    {"input": "Combien coute la livraison express ?", "expected_contains": ["9,90"]},
    {"input": "Quels sont les horaires du service client", "expected_contains": ["9 h"]},
]


def _bench_questions() -> list[dict]:
    rows = [json.loads(line) for line in (ROOT / "evals" / "datasets" / "golden.jsonl").read_text().splitlines() if line]
    return [r for r in rows if r["expected_intent"] == "knowledge"] + BENCH_PARAPHRASES


def _bench_system() -> str:
    docs = "\n\n".join(f"### {p.name}\n{p.read_text(encoding='utf-8')}" for p in sorted((ROOT / "docs" / "knowledge").glob("*.md")))
    return ("Tu es l'agent Connaissance de ShopAssist, une boutique en ligne. Réponds en français, en deux phrases au plus, "
            "uniquement à partir de la base documentaire ci-dessous, et cite le document source entre parenthèses. "
            "Si la réponse n'y figure pas, dis que tu ne l'as pas trouvée.\n\nBase documentaire :\n\n" + docs)


def _ok(answer: str, expected: list) -> bool:
    low = answer.lower()
    return all(any(x.lower() in low for x in (e if isinstance(e, list) else [e])) for e in expected)


def _embed(client, text: str) -> list[float]:
    r = client.invoke_model(modelId="amazon.titan-embed-text-v2:0", body=json.dumps({"inputText": text, "normalize": True}))
    return json.loads(r["body"].read())["embedding"]


def bench(a) -> None:
    rt = _session().client("bedrock-runtime")
    main, small = PRICING_PREFIX["nova-2-lite"], PRICING_PREFIX["nova-micro"]
    price = {main: _price_list(main), small: _price_list(small)}
    model_id = {main: "eu.amazon.nova-2-lite-v1:0", small: "eu.amazon.nova-micro-v1:0"}
    system, questions = _bench_system(), _bench_questions()[: a.n]
    configs = [("Référence (Nova 2 Lite)", main, False, False), ("+ cache de prompt", main, True, False),
               ("+ petit modèle (Nova Micro)", small, True, False), ("+ cache sémantique", small, True, True)]
    print(f"{len(questions)} questions de la FAQ · préfixe stable de {len(system)} caractères (consignes + base documentaire)\n")
    print(f"{'Configuration':<28}{'Appels':>7}{'Entrée':>8}{'dont cache':>11}{'Sortie':>8}{'Coût $':>10}{'Qualité':>9}{'Gain':>7}")
    hits_total = 0
    ref = None
    for label, prefix, cached, semantic in configs:
        p = price[prefix]
        calls = tin = tcache = tout = ok = 0
        cost, memo = 0.0, []
        for q in questions:
            if semantic:
                vec = _embed(rt, q["input"])
                cost += len(q["input"]) / 4 * 0.00002 / 1000             # Titan Embeddings v2 : 0,02 $ par million
                hit = next((ans for v, ans in memo if sum(x * y for x, y in zip(vec, v)) >= a.threshold), None)
                if hit is not None:
                    ok += _ok(hit, q["expected_contains"])
                    hits_total += 1
                    continue
            sys_blocks = [{"text": system}] + ([{"cachePoint": {"type": "default"}}] if cached else [])
            r = rt.converse(modelId=model_id[prefix], system=sys_blocks,
                            messages=[{"role": "user", "content": [{"text": q["input"]}]}],
                            inferenceConfig={"maxTokens": 200, "temperature": 0})
            u = r["usage"]
            answer = r["output"]["message"]["content"][0]["text"]
            read = u.get("cacheReadInputTokens", 0)
            calls, tin, tcache, tout = calls + 1, tin + u["inputTokens"] + read, tcache + read, tout + u["outputTokens"]
            cost += (u["inputTokens"] * p["input-tokens"] + read * p.get("cache-read-input-token-count", p["input-tokens"])
                     + u["outputTokens"] * p["output-tokens"]) / 1e6
            ok += _ok(answer, q["expected_contains"])
            if semantic:
                memo.append((vec, answer))
        ref = ref or cost
        print(f"{label:<28}{calls:>7}{tin:>8}{tcache:>11}{tout:>8}{cost:>10.5f}{f'{ok}/{len(questions)}':>9}"
              f"{f'-{(1 - cost / ref) * 100:.0f} %' if cost < ref else '—':>7}".replace(".", ","))
    print(f"\nCache sémantique : {hits_total} réponse(s) servie(s) sans appel au modèle (similarité ≥ {a.threshold})"
          .replace(".", ","))
    print("Inférence par lots : -50 % sur l'entrée et la sortie, réponse en différé (pas pour un chat).")


# --- 14.5 Quotas et capacité ---------------------------------------------------------------------------------------------

def quotas(a) -> None:
    sq = _session().client("service-quotas")
    print(f"AWS · Bedrock · {REGION} (Service Quotas)")
    for page in sq.get_paginator("list_service_quotas").paginate(ServiceCode="bedrock"):
        for q in page["Quotas"]:
            name = q["QuotaName"]
            if name.startswith("Cross-region model inference") and any(m in name for m in ("Nova 2 Lite", "Nova Micro")):
                label = name.replace("Cross-region model inference ", "").replace(" for Amazon ", " · ")
                print(f"  {label[:60]:<60} {q['Value']:>12,.0f}".replace(",", " "))
    print("\nAzure · Foundry · swedencentral (az cognitiveservices usage list)")
    try:
        out = subprocess.run(["az", "cognitiveservices", "usage", "list", "-l", "swedencentral", "-o", "json"],
                             capture_output=True, text=True, check=True).stdout
        for u in json.loads(out):
            n = u["name"]["value"]
            if any(k in n for k in ("DataZoneStandard.gpt-5.5", "DataZoneStandard.gpt-5.4-mini")) and u["limit"]:
                label = n.replace("OpenAI.DataZoneStandard.", "") + " · milliers de tokens par minute"
                print(f"  {label[:60]:<60} {u['currentValue']:>5,.0f} / {u['limit']:>5,.0f}".replace(",", " "))
    except (subprocess.CalledProcessError, FileNotFoundError, json.JSONDecodeError):
        print("  indisponible (az login ?)")
    print(f"\nGoogle Cloud · Vertex AI · europe-west1 (Cloud Quotas)")
    try:
        out = subprocess.run(["gcloud", "beta", "quotas", "info", "list", "--service=aiplatform.googleapis.com",
                              f"--project={GCP_PROJECT}", "--format=json", "--filter=quotaId~GenerateContentInputTokens"],
                             capture_output=True, text=True, check=True, timeout=120).stdout
        for q in json.loads(out)[: a.top]:
            dims = q.get("dimensionsInfos") or []
            for d in dims:
                loc = (d.get("dimensions") or {}).get("region", "global")
                if loc in ("europe-west1", "global"):
                    print(f"  {q['quotaId'][:60]:<60} {loc:<13} {d.get('details', {}).get('value', '?')}")
                    break
    except (subprocess.CalledProcessError, FileNotFoundError, json.JSONDecodeError, subprocess.TimeoutExpired):
        print("  indisponible (gcloud beta quotas)")


def _provisioned_hour(prefix: str, term: str) -> tuple[float, str]:
    """Prix horaire d'une unité de débit provisionné (Bedrock), dans la région ou, à défaut, en us-east-1."""
    pricing = _session().client("pricing", region_name="us-east-1")
    for region, code in ((REGION, "EUC1"), ("us-east-1", "USE1")):
        for page in pricing.get_paginator("get_products").paginate(
                ServiceCode="AmazonBedrock", Filters=[{"Type": "TERM_MATCH", "Field": "regionCode", "Value": region}]):
            for item in page["PriceList"]:
                d = json.loads(item)
                if d["product"]["attributes"].get("usagetype") == f"{code}-{prefix}-ProvisionedThroughput-{term}-ModelUnits":
                    for t in d["terms"].get("OnDemand", {}).values():
                        for pd in t["priceDimensions"].values():
                            return float(pd["pricePerUnit"]["USD"]), region
    raise SystemExit(f"Pas de débit provisionné publié pour {prefix}")


def breakeven(a) -> None:
    """À la demande ou débit provisionné : à partir de combien de conversations par mois le provisionné est-il rentable ?"""
    p = _price_list(PRICING_PREFIX[a.model])
    if not a.unit_hour:
        a.unit_hour, where = _provisioned_hour(PRICING_PREFIX[a.model], a.term)
        if where != REGION:
            print(f"(débit provisionné non proposé en {REGION} : prix de {where}, engagement {a.term})")
    per_conv = (a.tokens_in * p["input-tokens"] + a.tokens_out * p["output-tokens"]) / 1e6
    monthly_pt = a.unit_hour * 24 * 30 * a.units
    conv = monthly_pt / per_conv
    print(f"{a.model} · conversation type : {a.tokens_in} tokens en entrée, {a.tokens_out} en sortie")
    print(f"  À la demande        : {per_conv * 1000:.2f} $ les 1 000 conversations".replace(".", ","))
    print(f"  Débit provisionné   : {a.units} unité(s) × {a.unit_hour:.2f} $/h × 24 h × 30 j = {monthly_pt:,.0f} $/mois"
          .replace(",", " ").replace(".", ","))
    print(f"  Point d'équilibre   : {conv:,.0f} conversations par mois, soit {conv / 30 / 86400:.1f} par seconde en continu"
          .replace(",", " ").replace(".", ","))
    print(f"  ShopAssist (tournage) : quelques centaines par jour → à la demande, très loin du seuil")


def compare(a) -> None:
    """14.6 Même suite d'évaluation, plusieurs modèles : qualité et coût côte à côte."""
    print(f"{'Modèle principal':<22}{'Exactitude':>11}{'Routage':>9}{'Règles':>8}{'p95 (s)':>9}{'€/conv.':>10}{'Portes':>8}")
    for path in sorted((ROOT / "evals" / "reports").glob("eval-local-*.json")):
        r = json.loads(path.read_text())
        s = r["scores"]
        ok = all(g["ok"] for g in r["gates"])
        print(f"{r.get('label') or path.stem:<22}{s['correctness'] * 100:>10.0f}%{s['routing'] * 100:>8.0f}%"
              f"{s['business_rules'] * 100:>7.0f}%{r['p95_latency_s']:>9.1f}{r.get('cost_per_conversation_eur', 0):>10.5f}"
              f"{'OK' if ok else 'ÉCHEC':>8}".replace(".", ","))


def converse(a) -> None:
    """14.3 Une conversation de plusieurs tours, avec les tokens consommés et le budget de la conversation."""
    import httpx
    used = 0
    for i, q in enumerate(a.q, 1):
        r = httpx.post(f"{a.api}/chat/sync", json={"customer_id": a.customer, "message": q, "thread_id": a.thread},
                       timeout=120).json()
        trace = r.get("trace") or []
        turn = sum(int((s.get("tokens") or {}).get("inputTokens") or 0) + int((s.get("tokens") or {}).get("outputTokens") or 0)
                   for s in trace)
        used += turn
        stop = next((s for s in trace if s.get("step") == "budget"), None)
        print(f"Tour {i} · {q}")
        if stop:
            print(f"  ⛔ budget atteint : {stop['tokens_used']} tokens consommés pour un budget de {stop['budget']} · aucun appel de modèle")
        else:
            print(f"  {r.get('intent')} · {turn} tokens ce tour · {used} depuis le début · {float(r.get('cost_eur') or 0):.4f} €"
                  .replace(".", ","))
        print(f"  → {' '.join((r.get('answer') or '').replace('*', '').split())[:92]}…")


def spike(a) -> None:
    import httpx
    for _ in range(a.count):
        httpx.post(f"{a.api}/chat/sync", json={"customer_id": "OPS", "message": "Rapport des ventes par produit"}, timeout=60)
    print(f"{a.count} rapports générés")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("bill"); p.add_argument("--since"); p.add_argument("--top", type=int, default=8); p.set_defaults(fn=bill)
    p = sub.add_parser("prices"); p.add_argument("--model", default="nova-2-lite", choices=list(PRICING_PREFIX)); p.set_defaults(fn=prices)
    p = sub.add_parser("reconcile"); p.add_argument("--day"); p.set_defaults(fn=reconcile)
    p = sub.add_parser("bench"); p.add_argument("--n", type=int, default=20); p.add_argument("--threshold", type=float, default=0.85)
    p.set_defaults(fn=bench)
    p = sub.add_parser("quotas"); p.add_argument("--top", type=int, default=6); p.set_defaults(fn=quotas)
    p = sub.add_parser("breakeven"); p.add_argument("--model", default="nova-2-lite", choices=list(PRICING_PREFIX))
    p.add_argument("--tokens-in", type=int, default=3000); p.add_argument("--tokens-out", type=int, default=250)
    p.add_argument("--unit-hour", type=float, default=0.0, help="prix d'une unité de débit provisionné, $/h")
    p.add_argument("--units", type=int, default=1); p.add_argument("--term", default="6months", choices=["NoCommit", "1month", "6months"])
    p.set_defaults(fn=breakeven)
    p = sub.add_parser("converse"); p.add_argument("--api", default=os.getenv("API_URL", "http://localhost:8080"))
    p.add_argument("--thread", default=f"budget-{int(time.time())}"); p.add_argument("--customer", default="C001")
    p.add_argument("--q", action="append", required=True); p.set_defaults(fn=converse)
    p = sub.add_parser("compare"); p.set_defaults(fn=compare)
    p = sub.add_parser("spike"); p.add_argument("--api", default="http://localhost:8080"); p.add_argument("--count", type=int, default=50)
    p.set_defaults(fn=spike)
    a = ap.parse_args(); a.fn(a)
