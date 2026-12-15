"""Agent Analyste : graphe LangGraph « écrire le code → l'exécuter dans le bac à sable → rédiger le rapport ».

Avec LLM_PROVIDER=fake, le code est produit à partir de modèles de requêtes connus (déterministe, pour les tests).
En cloud, il est écrit par le modèle principal, puis exécuté de la même façon dans le bac à sable du cloud.
"""
from __future__ import annotations

import re
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from shopassist_domain import ORDERS
from .sandbox import run_code

DELAYS_BY_CARRIER = '''
from collections import defaultdict
from datetime import date
stats = defaultdict(lambda: {"livraisons": 0, "retards": 0, "jours": 0})
for o in DATA["orders"]:
    if not o["carrier"] or not o["promised_date"] or not o["delivered_date"]:
        continue
    s = stats[o["carrier"]]
    s["livraisons"] += 1
    late = (date.fromisoformat(o["delivered_date"]) - date.fromisoformat(o["promised_date"])).days
    if late > 0:
        s["retards"] += 1
        s["jours"] += late
print("| Transporteur | Livraisons | En retard | Retard moyen (j) |")
print("|---|---|---|---|")
for carrier, s in sorted(stats.items(), key=lambda kv: -kv[1]["retards"]):
    avg = round(s["jours"] / s["retards"], 1) if s["retards"] else 0
    print(f"| {carrier} | {s['livraisons']} | {s['retards']} | {avg} |")
try:                                   # graphique (matplotlib, présent dans AgentCore Code Interpreter)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    names = sorted(stats, key=lambda k: -stats[k]["retards"])
    fig, ax = plt.subplots(figsize=(6, 3.2))
    ax.bar(names, [stats[n]["retards"] for n in names], color="#4f8cff")
    ax.set_title("Livraisons en retard par transporteur")
    ax.set_ylabel("Commandes en retard")
    fig.tight_layout()
    fig.savefig("chart.png", dpi=120)
except ImportError:
    pass
'''

REVENUE_BY_PRODUCT = '''
from collections import Counter
c = Counter()
for o in DATA["orders"]:
    for sku in o["items"]:
        c[sku] += 1
print("| Produit | Commandes |")
print("|---|---|")
for sku, n in c.most_common():
    print(f"| {sku} | {n} |")
'''


class State(TypedDict, total=False):
    request: str
    code: str
    result: dict
    report: str


def write_code(state: State) -> dict:
    q = state["request"].lower()
    code = DELAYS_BY_CARRIER if re.search(r"retard|transporteur|livraison", q) else REVENUE_BY_PRODUCT
    return {"code": code}


def execute(state: State) -> dict:
    data = {"orders": list(ORDERS.values())}   # en cloud : extraction depuis l'entrepôt de données ops
    return {"result": run_code(state["code"], data)}


def report(state: State) -> dict:
    r = state["result"]
    if not r["ok"]:
        return {"report": f"Le calcul a échoué dans le bac à sable : {r['error']}"}
    chart = "\n\nGraphique joint (PNG)." if r.get("chart_png_base64") else ""
    return {"report": f"Rapport généré par l'agent Analyste :\n\n{r['stdout']}{chart}"}


def build_graph():
    g = StateGraph(State)
    g.add_node("write_code", write_code)
    g.add_node("execute", execute)
    g.add_node("report", report)
    g.add_edge(START, "write_code")
    g.add_edge("write_code", "execute")
    g.add_edge("execute", "report")
    g.add_edge("report", END)
    return g.compile()
