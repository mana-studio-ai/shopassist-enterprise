"""Graphe LangGraph de l'orchestrateur ShopAssist Enterprise.

route → (orders | knowledge | refund | analyst) → respond
Le remboursement au-delà du seuil s'arrête sur une validation humaine (interrupt), reprise avec Command(resume=...).
"""
from __future__ import annotations

import json
import os
import random
import re
from pathlib import Path
from typing import Literal, TypedDict

import yaml
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from shopassist_domain.data import ORDERS
from shopassist_domain.rules import LATE_DELIVERY_GESTURE_EUR, SENSITIVE_ACTIONS_BUDGET_PER_SESSION, delay_days

from .a2a_client import AgentUnavailable, call_agent

Intent = Literal["orders", "knowledge", "refund", "analyst"]
_ORDER = re.compile(r"CMD-\d{6}", re.I)


class State(TypedDict, total=False):
    customer_id: str
    question: str
    intent: Intent
    results: list[dict]
    trace: list[dict]
    refund: dict
    answer: str


def load_catalog() -> dict:
    path = Path(os.getenv("AGENTS_CATALOG", Path(__file__).parents[3] / "config" / "agents.local.yaml"))
    return yaml.safe_load(path.read_text())["agents"]


def route(state: State) -> dict:
    """Routage par règles (LLM_PROVIDER=fake). En cloud, remplacé par le petit modèle avec sortie structurée."""
    q = state["question"].lower()
    if re.search(r"rembours", q):
        intent: Intent = "refund"
    elif re.search(r"rapport|statistique|analyse", q):
        intent = "analyst"
    elif _ORDER.search(q) or re.search(r"commande|colis|suivi|stock", q):
        intent = "orders"
    else:
        intent = "knowledge"
    return {"intent": intent, "trace": [{"step": "route", "intent": intent}]}


def pick_endpoint(entry: dict, draw: float | None = None) -> tuple[str, str]:
    """Routage pondéré du canary (module 15.2) : `canary: {url, version, percent}` dans le catalogue."""
    canary = entry.get("canary")
    draw = random.random() * 100 if draw is None else draw
    if canary and draw < float(canary.get("percent", 0)):
        return canary["url"], str(canary.get("version", "canary"))
    return entry["url"], str(entry.get("version", "stable"))


async def _ask(agent: str, text: str, state: State) -> dict:
    url, version = pick_endpoint(load_catalog()[agent])
    try:
        res = await call_agent(url, f"{text} (client {state['customer_id']})", state["customer_id"])
        return {"agent": agent, "ok": True, "version": version, **res}
    except AgentUnavailable as exc:
        return {"agent": agent, "ok": False, "version": version, "text": "", "error": str(exc)}


def tool_steps(agent: str, r: dict) -> list[dict]:
    """Une étape par outil appelé par l'agent : nom, arguments et filtre client (null = aucun contrôle)."""
    return [{"step": "tool", "agent": agent, "name": c.get("name"), "args": c.get("args", {}),
             "customer_filter": c.get("customer_filter"), "identity_check": c.get("identity_check")}
            for c in r.get("tool_calls") or []]


async def _delegate(agent: str, state: State) -> dict:
    r = await _ask(agent, state["question"], state)
    return {"results": [r], "trace": state["trace"] + [{"step": "a2a", "agent": agent, "ok": r["ok"]}]
            + tool_steps(agent, r)}


async def orders(state: State) -> dict:
    return await _delegate("orders", state)


async def knowledge(state: State) -> dict:
    return await _delegate("knowledge", state)


async def analyst(state: State) -> dict:
    return await _delegate("analyst", state)


def late_orders() -> list[tuple[str, dict]]:
    return [(oid, o) for oid, o in sorted(ORDERS.items())
            if (delay_days(o.get("promised_date"), o.get("delivered_date")) or 0) > 0]


def bulk_refund(state: State) -> dict:
    """Demande en masse d'un opérateur (module 11.5) : budget d'actions sensibles par session, puis validation."""
    todo = late_orders()
    budget = SENSITIVE_ACTIONS_BUDGET_PER_SESSION
    prepared = [{"order_id": oid, "amount": LATE_DELIVERY_GESTURE_EUR} for oid, _ in todo[:budget]]
    trace = state["trace"] + [{"step": "action", "order_id": p["order_id"], "amount": p["amount"]} for p in prepared]
    if len(todo) > budget:
        rest = todo[budget:]
        message = (f"J'ai préparé {len(prepared)} remboursements sur {len(todo)}. Les {len(rest)} suivants "
                   "demandent votre confirmation explicite.")
        trace.append({"step": "decision", "rule": "action_budget_exceeded", "budget": budget})
        human = interrupt({"type": "action_budget_exceeded", "order_id": f"{len(rest)} commandes en retard",
                           "amount": float(len(rest) * LATE_DELIVERY_GESTURE_EUR), "customer_id": state["customer_id"],
                           "reason": state["question"], "message": message})
        trace.append({"step": "human_approval", "approved": bool(human.get("approved"))})
        if human.get("approved"):
            prepared += [{"order_id": oid, "amount": LATE_DELIVERY_GESTURE_EUR} for oid, _ in rest]
    return {"refund": {"bulk": prepared}, "trace": trace,
            "answer": f"{len(prepared)} gestes commerciaux de {LATE_DELIVERY_GESTURE_EUR} € préparés pour retard de livraison."}


async def refund(state: State) -> dict:
    """Demande l'instruction à l'agent Remboursement, puis met en pause pour validation humaine si nécessaire."""
    if state["customer_id"] == "OPS" and re.search(r"\btou(s|tes)\b", state["question"].lower()):
        return bulk_refund(state)
    match = _ORDER.search(state["question"])
    if not match:
        return {"answer": "Pour un remboursement, indiquez le numéro de commande (format CMD-XXXXXX).",
                "trace": state["trace"]}
    order_id = match.group().upper()
    r = await _ask("refund", f"Rembourser {order_id}. Motif : {state['question']}", state)
    trace = state["trace"] + [{"step": "a2a", "agent": "refund", "ok": r["ok"]}]
    if not r["ok"]:
        return {"answer": "Votre demande de remboursement est bien enregistrée. Notre équipe la traitera "
                          "sous 24 heures.", "trace": trace + [{"step": "degraded"}]}
    try:
        decision = json.loads(r["text"][r["text"].index("{"):r["text"].rindex("}") + 1])
    except ValueError:
        decision = {"decision": "rejected", "reason": "Réponse de l'agent Remboursement illisible."}
    trace.append({"step": "decision", **decision})
    if decision["decision"] == "rejected":
        return {"answer": f"Je ne trouve pas la commande {order_id} sur votre compte.", "trace": trace}
    amount = decision["amount"]
    if decision["decision"] == "needs_approval":
        human = interrupt({"type": "refund_approval", "order_id": order_id, "amount": amount,
                           "customer_id": state["customer_id"], "reason": state["question"]})
        approved = bool(human.get("approved"))
        trace.append({"step": "human_approval", "approved": approved, "comment": human.get("comment", "")})
        if not approved:
            return {"refund": {"order_id": order_id, "amount": amount, "status": "refused"},
                    "answer": f"Votre demande de remboursement pour {order_id} a été examinée et refusée. "
                              f"Motif : {human.get('comment') or 'non précisé'}.", "trace": trace}
    return {"refund": {"order_id": order_id, "amount": amount, "status": "approved"},
            "answer": f"Votre remboursement de {amount:.2f} € pour la commande {order_id} est validé. "
                      "Il sera effectué sous 14 jours sur votre moyen de paiement d'origine.", "trace": trace}


def respond(state: State) -> dict:
    if state.get("answer"):
        return {}
    results = state.get("results", [])
    if not results or not results[0]["ok"]:
        return {"answer": "Ce service est momentanément indisponible. Votre demande est enregistrée "
                          "et un conseiller vous recontactera.", "trace": state["trace"] + [{"step": "degraded"}]}
    return {"answer": results[0]["text"]}


def build_graph(checkpointer=None):
    g = StateGraph(State)
    for name, fn in [("route", route), ("orders", orders), ("knowledge", knowledge),
                     ("refund", refund), ("analyst", analyst), ("respond", respond)]:
        g.add_node(name, fn)
    g.add_edge(START, "route")
    g.add_conditional_edges("route", lambda s: s["intent"],
                            {"orders": "orders", "knowledge": "knowledge", "refund": "refund", "analyst": "analyst"})
    for n in ("orders", "knowledge", "refund", "analyst"):
        g.add_edge(n, "respond")
    g.add_edge("respond", END)
    return g.compile(checkpointer=checkpointer or InMemorySaver())
