"""Module 16 : budget de temps, nouvelles tentatives avec backoff et jitter, réponses invalides, chaos, bascule de modèle."""
import asyncio
import random

import pytest

from shopassist_orchestrator import graph, resilience
from shopassist_orchestrator.a2a_client import AgentUnavailable
from shopassist_orchestrator.graph import CircuitBreaker


@pytest.fixture(autouse=True)
def fast(monkeypatch, tmp_path):
    monkeypatch.setenv("RETRY_BASE_S", "0.01"), monkeypatch.setenv("RETRY_CAP_S", "0.02")
    monkeypatch.setattr(graph, "BREAKER", CircuitBreaker(failures=2, cooldown_s=60))
    catalog = tmp_path / "c.yaml"
    catalog.write_text("agents:\n"
                       "  orders: { url: 'http://orders', auth: none, budget_s: 2 }\n"
                       "  refund: { url: 'http://refund', auth: none, budget_s: 2 }\n")
    monkeypatch.setenv("AGENTS_CATALOG", str(catalog))
    resilience.CHAOS.clear()
    yield
    resilience.CHAOS.clear()


def fake_agent(monkeypatch, outcomes: list):
    calls = []

    async def run(agent, url, customer_id, auth, message, timeout_s=None):
        calls.append(agent)
        out = outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return {"text": out}
    monkeypatch.setattr(graph, "_agent_tool", run)
    return calls


STATE = {"customer_id": "C001", "question": "Où est ma commande CMD-100001 ?", "trace": []}


def test_backoff_exponentiel_plafonne_avec_jitter(monkeypatch):
    monkeypatch.setenv("RETRY_BASE_S", "0.5"), monkeypatch.setenv("RETRY_CAP_S", "4")
    rng = random.Random(1)
    waits = [[resilience.backoff_s(i, rng) for _ in range(200)] for i in range(5)]
    assert max(waits[0]) <= 0.5 and max(waits[2]) <= 2 and max(waits[4]) <= 4   # plafond
    assert min(waits[3]) < 1 < max(waits[3])                                      # jitter : valeurs étalées


def test_reponse_invalide():
    assert resilience.invalid_reason("") == "réponse vide"
    assert "tronquée" in resilience.invalid_reason(resilience.TRUNCATED)
    assert resilience.invalid_reason('{"ok": true}') is None
    assert resilience.invalid_reason("Votre commande est en cours de livraison.") is None


def test_lecture_seule_nouvelle_tentative_puis_succes(monkeypatch):
    calls = fake_agent(monkeypatch, [AgentUnavailable("503"), "Commande CMD-100001 : en cours de livraison."])
    r = asyncio.run(graph._ask("orders", "suivi", STATE))
    assert r["ok"] and len(calls) == 2
    assert [a["ok"] for a in r["attempts"]] == [False, True] and "backoff_s" in r["attempts"][0]


def test_remboursement_jamais_rejoue(monkeypatch):
    calls = fake_agent(monkeypatch, [AgentUnavailable("503"), '{"decision": "approved"}'])
    r = asyncio.run(graph._ask("refund", "Rembourser CMD-100003", STATE))
    assert not r["ok"] and calls == ["refund"]


def test_reponse_tronquee_reessayee(monkeypatch):
    calls = fake_agent(monkeypatch, [resilience.TRUNCATED, "Commande en cours de livraison."])
    r = asyncio.run(graph._ask("orders", "suivi", STATE))
    assert r["ok"] and len(calls) == 2 and "tronquée" in r["attempts"][0]["error"]


def test_agent_lent_budget_depasse_puis_disjoncteur(monkeypatch):
    fake_agent(monkeypatch, ["ok"] * 10)
    resilience.set_chaos("orders", "slow", delay_s=5)
    first = asyncio.run(graph._ask("orders", "suivi", STATE))
    assert not first["ok"] and "budget de 2 s dépassé" in first["error"]
    second = asyncio.run(graph._ask("orders", "suivi", STATE))
    third = asyncio.run(graph._ask("orders", "suivi", STATE))
    assert (second["circuit"], third["circuit"]) == ("open", "open") and "non appelé" in third["error"]


def test_bascule_du_routeur_sur_le_modele_de_secours(monkeypatch):
    monkeypatch.setenv("BEDROCK_MODEL_FALLBACK", "eu.amazon.nova-lite-v1:0")
    seen = []

    def fake_bedrock(question, model=None):
        seen.append(model)
        if model == graph.ROUTER_UNAVAILABLE_MODEL:
            raise RuntimeError("ValidationException : The provided model identifier is invalid.")
        return "orders", model, {"inputTokens": 10, "outputTokens": 1}
    monkeypatch.setattr(graph, "route_with_bedrock", fake_bedrock)
    resilience.set_chaos("router", "down")
    step: dict = {}
    intent, model, _ = asyncio.run(graph.route_with_fallback(graph.route_with_bedrock, "Où est ma commande ?", step))
    assert (intent, model) == ("orders", "eu.amazon.nova-lite-v1:0")
    assert step["fallback"]["to"] == "eu.amazon.nova-lite-v1:0" and "invalid" in step["fallback"]["reason"]
