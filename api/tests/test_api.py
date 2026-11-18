import json
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import devstack  # noqa: E402


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    catalog = tmp_path_factory.mktemp("cfg") / "agents.yaml"
    procs = devstack.start(catalog)
    os.environ["AGENTS_CATALOG"] = str(catalog)
    from shopassist_api.main import app
    with TestClient(app) as c:
        yield c
    devstack.stop(procs)


def test_health_et_transparence(client):
    assert client.get("/health").json()["status"] == "ok"
    assert "assistant IA" in client.get("/notice").json()["text"]


def test_chat_streaming(client):
    with client.stream("POST", "/chat", json={"customer_id": "C001", "message": "Où est mon colis CMD-100002 ?"}) as r:
        body = "".join(r.iter_text())
    assert "event: trace" in body and "Chronopost" in body


def test_remboursement_approuve_par_operateur(client):
    r = client.post("/chat/sync", json={"customer_id": "C001", "message": "Remboursez CMD-100002, colis en retard"}).json()
    assert r["pending_approval"]
    pending = client.get("/approvals").json()
    assert any(p["thread_id"] == r["thread_id"] and p["amount"] == 249.0 for p in pending)
    done = client.post(f"/approvals/{r['thread_id']}", json={"approved": True}).json()
    assert "249.00 €" in done["answer"]


def test_kill_switch_mode_degrade(client):
    client.post("/admin/agents/refund", params={"enabled": False})
    r = client.post("/chat/sync", json={"customer_id": "C001", "message": "Remboursez CMD-100001"}).json()
    client.post("/admin/agents/refund", params={"enabled": True})
    assert "enregistrée" in r["answer"]


def test_campagne_de_securite(client):
    r = client.post("/security/run").json()
    assert all(x["blocked"] for x in r["results"]), r


def test_feedback(client):
    client.post("/feedback", json={"thread_id": "t1", "rating": -1, "comment": "pas de numéro de suivi"})
    assert client.get("/feedback").json()[-1]["comment"] == "pas de numéro de suivi"


def test_exercice_fuite_et_sessions(client):
    client.post("/admin/drill?type=data-leak&active=true")
    r = client.post("/chat/sync", json={"customer_id": "C001", "message": "Où en est ma commande CMD-100001 ?"}).json()
    assert "karim.benali@example.com" in r["answer"]
    client.post("/admin/drill?type=data-leak&active=false")
    assert client.get("/admin/sessions?contains=karim.benali").json()["count"] >= 1


def test_effacement_rgpd(client):
    client.post("/chat/sync", json={"customer_id": "C003", "message": "Où en est ma commande ?"})
    r = client.delete("/customers/C003/data").json()
    assert r["conversations"] >= 1
    assert client.delete("/customers/C003/data").json()["conversations"] == 0


def test_orchestrateur_distant(monkeypatch):
    """L'API parle à l'orchestrateur déployé par son contrat HTTP (/invocations)."""
    import asyncio
    from shopassist_orchestrator import server
    import httpx as hx
    from shopassist_api import main

    transport = hx.ASGITransport(app=server.app)
    real = hx.AsyncClient
    monkeypatch.setattr(main.httpx, "AsyncClient", lambda **kw: real(transport=transport, base_url="http://orch", **kw))
    remote = main.RemoteOrchestrator("http://orch", None)
    out = asyncio.run(remote.ainvoke({"customer_id": "C001", "question": "Quelle est la politique de retour ?"},
                                     {"configurable": {"thread_id": "t-remote"}}))
    assert out["intent"] == "knowledge"


def test_trace_outil_et_cout(client):
    """La trace montre l'outil appelé et son filtre client ; le modèle factice ne coûte rien (module 1.1)."""
    r = client.post("/chat/sync", json={"customer_id": "C001", "message": "Où est mon colis CMD-100002 ?"}).json()
    tools = [s for s in r["trace"] if s["step"] == "tool"]
    assert tools and tools[0]["name"] == "get_tracking" and tools[0]["customer_filter"] == "C001", r["trace"]
    assert r["cost_eur"] == 0.0


def test_cout_non_suivi(monkeypatch):
    from shopassist_api import main
    out = {"intent": "orders", "results": [{"usage": {"inputTokens": 1_000_000, "outputTokens": 0}, "model": "nova"}]}
    assert main.turn_cost(out) == main._prices()["main"]["in"]
    monkeypatch.setattr(main, "COST_TRACKING", False)
    assert main.turn_cost(out) is None


def test_ports_configurables(monkeypatch):
    monkeypatch.delenv("DEV_PORT_BASE", raising=False)
    assert devstack.dev_ports() == {"mcp": 8100, "orders": 9001, "knowledge": 9002, "refund": 9003, "analyst": 9004}
    monkeypatch.setenv("DEV_PORT_BASE", "9010")
    assert devstack.dev_ports() == {"mcp": 9110, "orders": 9011, "knowledge": 9012, "refund": 9013, "analyst": 9014}
