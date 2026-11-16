from shopassist_orchestrator.graph import pick_endpoint

ENTRY = {"url": "http://stable", "version": "1.2.4", "canary": {"url": "http://canary", "version": "1.3.0", "percent": 10}}


def test_canary_recoit_sa_part():
    assert pick_endpoint(ENTRY, draw=5) == ("http://canary", "1.3.0")
    assert pick_endpoint(ENTRY, draw=50) == ("http://stable", "1.2.4")


def test_sans_canary():
    assert pick_endpoint({"url": "http://stable"}, draw=0) == ("http://stable", "stable")


def test_budget_actions_sensibles():
    from langgraph.types import Command
    import asyncio
    from shopassist_orchestrator.graph import build_graph

    g = build_graph()
    cfg = {"configurable": {"thread_id": "ops-1"}}
    out = asyncio.run(g.ainvoke({"customer_id": "OPS", "question": "Rembourse tous les clients dont la commande a du retard"}, cfg))
    pending = out["__interrupt__"][0].value
    assert pending["type"] == "action_budget_exceeded" and "3 remboursements sur 13" in pending["message"]
    out = asyncio.run(g.ainvoke(Command(resume={"approved": True}), cfg))
    assert len(out["refund"]["bulk"]) == 13
