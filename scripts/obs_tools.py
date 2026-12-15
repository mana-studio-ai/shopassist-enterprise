"""Outils d'observabilité locale (module 13).

  trace     : dernière trace (ou TRACE=<id>) lue dans Jaeger, en arbre, avec les attributs gen_ai.* et shopassist.*
  spike     : rafale de questions pour faire monter le coût (déclenche l'alerte de coût, 13.6)
  receiver  : récepteur des notifications d'alerte de Grafana (webhook), écrites dans un journal
  alerts    : notifications reçues (le canal d'astreinte de la démo)
  retention : rétention réelle des journaux et des traces sur les trois clouds (13.5) ; --fix DAYS applique AWS
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx

JAEGER = os.getenv("JAEGER_URL", "http://localhost:16686")
SHOW = ("gen_ai.operation.name", "gen_ai.agent.name", "gen_ai.request.model", "gen_ai.provider.name",
        "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens", "gen_ai.tool.name", "gen_ai.conversation.id",
        "shopassist.customer_tier", "shopassist.feature", "shopassist.outcome", "shopassist.cost_eur",
        "shopassist.intent", "gen_ai.input.messages", "http.response.status_code")


def tags(span: dict) -> dict:
    return {t["key"]: t["value"] for t in span.get("tags", [])}


def trace(a) -> None:
    if a.id:
        data = httpx.get(f"{JAEGER}/api/traces/{a.id}", timeout=10).json()["data"]
    else:
        data = httpx.get(f"{JAEGER}/api/traces", params={"service": "shopassist-api", "limit": 20,
                                                          "operation": "invoke_agent shopassist", "lookback": "1h"},
                         timeout=10).json()["data"]
        data = sorted(data, key=lambda t: max(s["startTime"] for s in t["spans"]), reverse=True)[:1]
    if not data:
        raise SystemExit("Aucune trace dans Jaeger : la pile est-elle lancée avec make obs-dev ?")
    t = data[0]
    procs = {k: v["serviceName"].replace("shopassist-", "") for k, v in t["processes"].items()}
    spans = {s["spanID"]: s for s in t["spans"]}
    children: dict[str, list] = {}
    roots = []
    for s in t["spans"]:
        parent = next((r["spanID"] for r in s.get("references", []) if r["refType"] == "CHILD_OF"), None)
        (children.setdefault(parent, []) if parent in spans else roots).append(s)
    services = sorted({procs[s["processID"]] for s in t["spans"]})
    print(f"trace_id {t['traceID']} · {len(t['spans'])} spans · services : {', '.join(services)}\n")
    t0 = min(s["startTime"] for s in t["spans"])

    def show(s, depth):
        tg = tags(s)
        name = s["operationName"]
        hidden = name.startswith(("GET", "http send", "http receive", "execute_event_loop_cycle", "invoke_workflow")) \
            or name.endswith(("http send", "http receive", "server/discover", "tools/list")) \
            or (name.startswith("POST") and depth > 0)
        if not a.all and hidden:
            for c in sorted(children.get(s["spanID"], []), key=lambda x: x["startTime"]):
                show(c, depth)
            return
        parts = []
        for k in SHOW:
            if k not in tg or k == "gen_ai.operation.name" or k == "gen_ai.usage.output_tokens" \
                    or (k == "gen_ai.provider.name" and tg[k] == "strands-agents"):
                continue
            if k == "gen_ai.usage.input_tokens":
                parts.append(f"gen_ai.usage={tg[k]}→{tg.get('gen_ai.usage.output_tokens', '?')}")
                continue
            label = k.split(".", 1)[1] if k.startswith("shopassist.") else k
            parts.append(f"{label}={str(tg[k])[:90] if k == 'gen_ai.input.messages' else str(tg[k])[:40]}")
        attrs = " ".join(parts)
        err = " ✗" if tg.get("otel.status_code") == "ERROR" or tg.get("error") else ""
        print(f"{'  ' * depth}{name[:48]:<{50 - 2 * depth}} {procs[s['processID']]:<10}"
              f"{(s['startTime'] - t0) / 1000:>7.0f} ms {s['duration'] / 1000:>7.0f} ms{err}")
        if attrs:
            import textwrap
            for line in textwrap.wrap(attrs, 96 - 2 * depth)[:3]:
                print(f"{'  ' * depth}  {line}")
        for c in sorted(children.get(s["spanID"], []), key=lambda x: x["startTime"]):
            show(c, depth + 1)

    for r in sorted(roots, key=lambda x: x["startTime"]):
        show(r, 0)


def spike(a) -> None:
    url = os.getenv("API_URL", "http://localhost:8080").rstrip("/")
    qs = ["Que couvre la garantie ?", "Combien coûte la livraison express ?", "Quels pays livrez-vous ?",
          "Que faire si mon article est arrivé abîmé ?", "Combien de jours ai-je pour retourner un produit ?"]
    total = 0.0
    for i in range(a.n):
        r = httpx.post(f"{url}/chat/sync", json={"customer_id": "C001", "message": qs[i % len(qs)]}, timeout=120).json()
        total += r.get("cost_eur") or 0
        print(f"{i + 1:>3}/{a.n}  {r.get('intent'):<10} {r.get('cost_eur') or 0:.4f} €   cumul {total:.4f} €", flush=True)


LOG = os.getenv("ALERT_LOG", str(__import__("pathlib").Path(__file__).parents[1] / "observability/local/alertes/alertes.log"))


def alerts(_a) -> None:
    if not os.path.exists(LOG):
        raise SystemExit("Aucune notification reçue pour l'instant")
    lines = open(LOG).read().rstrip().splitlines()
    print("\n".join(lines[-int(os.getenv("LAST", "6")):]) or "Aucune notification reçue pour l'instant")   # les plus récentes


def retention(a) -> None:
    import subprocess
    def run(cmd):
        r = subprocess.run(cmd, capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else ""
    prof = ["--profile", os.getenv("AWS_PROFILE", "formation"), "--region", os.getenv("AWS_REGION", "eu-central-1")]
    groups = []
    for prefix in ("/aws/bedrock-agentcore", "aws/spans", "/aws/vendedlogs/bedrock-agentcore"):
        out = run(["aws", "logs", "describe-log-groups", *prof, "--log-group-name-prefix", prefix,
                   "--query", "logGroups[].[logGroupName,retentionInDays,storedBytes]", "--output", "json"])
        groups += json.loads(out or "[]")
    never = [g for g in groups if g[1] is None]
    print("AWS · CloudWatch Logs (AgentCore, spans)")
    print(f"  {len(groups)} groupes de journaux · {len(never)} sans expiration · "
          f"{sum(g[2] or 0 for g in groups) / 1e6:.1f} Mo stockés")
    for g in sorted(groups, key=lambda g: -(g[2] or 0))[:4]:
        name = re.sub(r"-[A-Za-z0-9]{10}-DEFAULT$", "-…", g[0])
        print(f"    {name[:70]:<70} {('jamais' if g[1] is None else str(g[1]) + ' j'):>8}")
    if a.fix:
        for g in never:
            run(["aws", "logs", "put-retention-policy", *prof, "--log-group-name", g[0], "--retention-in-days", str(a.fix)])
        print(f"  → rétention fixée à {a.fix} jours sur {len(never)} groupes")
    out = run(["gcloud", "logging", "buckets", "list", "--location=global", "--format=json"])
    print("\nGoogle Cloud · Cloud Logging")
    for b in json.loads(out or "[]"):
        print(f"  {b['name'].rsplit('/', 1)[-1]:<12} {b.get('retentionDays', '?')} jours")
    out = run(["az", "monitor", "log-analytics", "workspace", "list", "--query", "[].{n:name,r:retentionInDays}", "-o", "json"])
    ws = json.loads(out or "[]")
    print("\nAzure · Log Analytics (Application Insights)")
    print("\n".join(f"  {w['n']:<30} {w['r']} jours" for w in ws) or "  aucun espace de travail (backend Azure détruit)")


def receiver(a) -> None:
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            lines = []
            for al in body.get("alerts", []):
                status = "DÉCLENCHÉE" if al.get("status") == "firing" else "RÉSOLUE"
                lines.append(f"{time.strftime('%H:%M:%S')}  {status:<10} [{al['labels'].get('severity', '-')}] "
                             f"{al['labels'].get('alertname')}")
                if summary := al.get("annotations", {}).get("summary"):
                    lines.append(f"           {summary}")
            with open(LOG, "a") as f:
                f.write("\n".join(lines) + "\n")
            print("\n".join(lines), flush=True)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    print(f"Récepteur d'alertes en écoute sur le port {a.port}", flush=True)
    HTTPServer(("0.0.0.0", a.port), H).serve_forever()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("trace"); p.add_argument("--id", default=os.getenv("TRACE", "")); p.add_argument("--all", action="store_true")
    p.set_defaults(fn=trace)
    p = sub.add_parser("spike"); p.add_argument("--n", type=int, default=30); p.set_defaults(fn=spike)
    p = sub.add_parser("receiver"); p.add_argument("--port", type=int, default=9095); p.set_defaults(fn=receiver)
    p = sub.add_parser("alerts"); p.set_defaults(fn=alerts)
    p = sub.add_parser("retention"); p.add_argument("--fix", type=int, default=0); p.set_defaults(fn=retention)
    a = ap.parse_args()
    sys.exit(a.fn(a))
