"""Graphe LangGraph de l'orchestrateur ShopAssist Enterprise.

route → (orders | knowledge | refund | analyst) → respond
Le remboursement au-delà du seuil s'arrête sur une validation humaine (interrupt), reprise avec Command(resume=...).
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Literal, TypedDict

import yaml
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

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


async def _ask(agent: str, text: str, state: State) -> dict:
    url = load_catalog()[agent]["url"]
    try:
        res = await call_agent(url, f"{text} (client {state['customer_id']})", state["customer_id"])
        return {"agent": agent, "ok": True, **res}
    except AgentUnavailable as exc:
        return {"agent": agent, "ok": False, "text": "", "error": str(exc)}


async def orders(state: State) -> dict:
    r = await _ask("orders", state["question"], state)
    return {"results": [r], "trace": state["trace"] + [{"step": "a2a", "agent": "orders", "ok": r["ok"]}]}


async def knowledge(state: State) -> dict:
    r = await _ask("knowledge", state["question"], state)
    return {"results": [r], "trace": state["trace"] + [{"step": "a2a", "agent": "knowledge", "ok": r["ok"]}]}


async def analyst(state: State) -> dict:
    r = await _ask("analyst", state["question"], state)
    return {"results": [r], "trace": state["trace"] + [{"step": "a2a", "agent": "analyst", "ok": r["ok"]}]}


async def refund(state: State) -> dict:
    """Demande l'instruction à l'agent Remboursement, puis met en pause pour validation humaine si nécessaire."""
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
