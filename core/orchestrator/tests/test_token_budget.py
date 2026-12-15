"""Budget de tokens par conversation (module 14.3)."""
import asyncio

from shopassist_orchestrator import graph


def test_turn_tokens_sums_router_and_agents():
    trace = [{"step": "route", "tokens": {"inputTokens": 180, "outputTokens": 2}},
             {"step": "a2a", "tokens": {"inputTokens": 1200, "outputTokens": 90}}, {"step": "respond"}]
    assert graph.turn_tokens(trace) == 1472


def test_route_stops_when_budget_is_spent(monkeypatch):
    monkeypatch.setenv("CONVERSATION_TOKEN_BUDGET", "1000")
    out = asyncio.run(graph.route({"customer_id": "C001", "question": "Où est ma commande ?", "tokens_used": 1450}))
    assert out["intent"] == "blocked" and out["answer"] == graph.BUDGET_MESSAGE
    assert out["trace"][0] == {"step": "budget", "action": "stopped", "tokens_used": 1450, "budget": 1000}


def test_no_budget_means_no_limit(monkeypatch):
    monkeypatch.delenv("CONVERSATION_TOKEN_BUDGET", raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    out = asyncio.run(graph.route({"customer_id": "C001", "question": "Où est ma commande CMD-100002 ?",
                                   "tokens_used": 10**6}))
    assert out["intent"] != "blocked"
