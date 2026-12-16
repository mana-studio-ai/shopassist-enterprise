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
    from shopassist_orchestrator import pricing
    from shopassist_api import main
    usage = {"inputTokens": 1_000_000, "outputTokens": 0}
    p = pricing.prices()
    assert pricing.cost_eur("eu.amazon.nova-2-lite-v1:0", usage) == round(
        p["by_model"]["eu.amazon.nova-2-lite-v1:0"]["in_usd"] * p["usd_eur"], 6)
    assert pricing.cost_eur("fake-orders", usage) == 0.0
    trace = [{"step": "route", "cost_eur": 0.001}, {"step": "a2a", "cost_eur": 0.002}, {"step": "tool", "agent_cost_eur": 0.002}]
    assert main.turn_cost(trace) == 0.003
    monkeypatch.setenv("COST_TRACKING", "false")
    assert pricing.cost_eur("eu.amazon.nova-2-lite-v1:0", usage) is None and main.turn_cost(trace) is None


def test_refus_arrive_dans_la_conversation(client):
    """Approbation (module 2.3) : la décision de l'opérateur est renvoyée au chat de la conversation."""
    r = client.post("/chat/sync", json={"customer_id": "C001", "message": "Je veux être remboursée de ma commande CMD-100002."}).json()
    assert r["pending_approval"]
    client.post(f"/approvals/{r['thread_id']}", json={"approved": False, "comment": "Colis en cours de livraison"})
    updates = client.get(f"/threads/{r['thread_id']}/updates").json()
    assert len(updates) == 1 and "Colis en cours de livraison" in updates[0]["answer"]
    assert client.get(f"/threads/{r['thread_id']}/updates").json() == []


def test_ports_configurables(monkeypatch):
    monkeypatch.delenv("DEV_PORT_BASE", raising=False)
    assert devstack.dev_ports() == {"mcp": 8100, "orders": 9001, "knowledge": 9002, "refund": 9003, "analyst": 9004,
                                    "loyalty_tools": 8105, "loyalty": 9005}
    monkeypatch.setenv("DEV_PORT_BASE", "9010")
    assert devstack.dev_ports() == {"mcp": 9110, "orders": 9011, "knowledge": 9012, "refund": 9013, "analyst": 9014,
                                    "loyalty_tools": 9115, "loyalty": 9015}


def test_fidelite_geste_et_validation(client):
    """Défi final (module 18) : geste de 15 € accordé par l'agent, 50 € en validation humaine, sans appel d'outil."""
    r = client.post("/chat/sync", json={"customer_id": "C001",
                                        "message": "Ma commande est arrivée en retard, vous pouvez faire un geste ?"}).json()
    assert r["intent"] == "loyalty" and "15.00 €" in r["answer"] and not r["pending_approval"]
    assert any(s.get("step") == "tool" and s.get("name") == "grant_gesture" for s in r["trace"])
    r = client.post("/chat/sync", json={"customer_id": "C001", "message": "Je veux un geste de 50 euros"}).json()
    assert r["pending_approval"] and "conseiller" in r["answer"]
    assert not any(s.get("step") == "tool" for s in r["trace"])
    pending = [p for p in client.get("/approvals").json() if p["thread_id"] == r["thread_id"]]
    assert pending[0]["type"] == "loyalty_gesture" and pending[0]["amount"] == 50
    done = client.post(f"/approvals/{r['thread_id']}", json={"approved": True, "comment": ""}).json()
    assert "50.00 €" in done["answer"] and "conseiller a validé" in done["answer"]


def _remote(monkeypatch):
    """API branchée sur l'orchestrateur par son contrat HTTP, comme sur AgentCore (orchestrateur distant)."""
    import httpx as hx
    from shopassist_api import main
    from shopassist_orchestrator import server
    monkeypatch.setattr(main, "GRAPH", main.RemoteOrchestrator("http://orch", None, hx.ASGITransport(app=server.app)))
    return server


def test_approbation_orchestrateur_distant_sans_etat(client, monkeypatch):
    """Vidéo 4.10 : la reprise arrive dans une microVM neuve (état LangGraph perdu) et aboutit quand même."""
    from shopassist_orchestrator.graph import build_graph
    server = _remote(monkeypatch)
    r = client.post("/chat/sync", json={"customer_id": "C001", "message": "Remboursez CMD-100002, colis en retard"}).json()
    assert r["pending_approval"]
    monkeypatch.setattr(server, "GRAPH", build_graph())            # nouvelle microVM : point de sauvegarde vide
    done = client.post(f"/approvals/{r['thread_id']}", json={"approved": True, "comment": "recette"})
    assert done.status_code == 200, done.text
    body = done.json()
    assert "249.00 €" in body["answer"] and not body["pending_approval"]
    steps = [s["step"] for s in body["trace"]]
    assert steps[-2:] == ["human_approval", "resume"] and "a2a" in steps   # trace du tour initial conservée
    assert r["thread_id"] not in {p["thread_id"] for p in client.get("/approvals").json()}


def test_approbation_orchestrateur_distant_meme_session(client, monkeypatch):
    """Cas nominal : même microVM, le graphe reprend sur son point de sauvegarde (pas de reprise sans état)."""
    _remote(monkeypatch)
    r = client.post("/chat/sync", json={"customer_id": "C001", "message": "Remboursez CMD-100002, colis en retard"}).json()
    body = client.post(f"/approvals/{r['thread_id']}", json={"approved": False, "comment": "hors délai"}).json()
    assert "refusée" in body["answer"] and "resume" not in [s["step"] for s in body["trace"]]


def test_echec_de_reprise_garde_la_demande(client, monkeypatch):
    """Orchestrateur en erreur : réponse JSON 502 (plus de corps vide), la demande reste à valider."""
    from shopassist_api import main
    server = _remote(monkeypatch)
    r = client.post("/chat/sync", json={"customer_id": "C001", "message": "Remboursez CMD-100002, colis en retard"}).json()
    from shopassist_orchestrator.graph import build_graph
    monkeypatch.setattr(server, "GRAPH", build_graph())
    monkeypatch.setitem(main.PENDING_TRACES, r["thread_id"], [])
    monkeypatch.setattr(main, "RemoteOrchestrator", type("Autre", (), {}))   # la demande n'est plus renvoyée
    bad = client.post(f"/approvals/{r['thread_id']}", json={"approved": True})
    assert bad.status_code == 502 and "HTTP 409" in bad.json()["detail"]
    assert r["thread_id"] in {p["thread_id"] for p in client.get("/approvals").json()}


def test_orchestrateur_jwt_transmet_le_jeton(client, monkeypatch):
    """Module 5.1 : orchestrateur en JWT, l'API transmet le jeton du client (pas de SigV4) ; sans jeton, 401."""
    import httpx as hx
    from shopassist_api import main
    from shopassist_domain import agentcore
    seen = []

    def handler(request):
        seen.append(request.headers.get("authorization"))
        return hx.Response(200, json={"intent": "orders", "answer": "ok", "trace": [], "pending_approval": None})
    monkeypatch.setattr(agentcore, "resolve", lambda url, mcp=False: "https://runtime.example/invocations")
    monkeypatch.setattr(main, "GRAPH", main.RemoteOrchestrator("agentcore://orchestrator", None,
                                                               hx.MockTransport(handler), jwt=True))
    assert client.post("/chat/sync", json={"customer_id": "C001", "message": "?"}).status_code == 401
    r = client.post("/chat/sync", json={"customer_id": "C001", "message": "?"}, headers={"Authorization": "Bearer abc"})
    assert r.status_code == 200 and seen == ["Bearer abc"]


def test_orchestrateur_foundry_jeton_entra(monkeypatch):
    """Module 6.7 : l'API appelle le hosted agent orchestrateur avec le jeton Entra de son identité managée."""
    import asyncio

    import httpx as hx
    from shopassist_api import main
    from shopassist_domain import foundry
    monkeypatch.setattr(foundry, "token", lambda scope=None: f"jeton:{scope}")
    seen = {}

    def handler(request: hx.Request):
        seen["url"], seen["auth"] = str(request.url), request.headers.get("authorization")
        seen["body"] = request.read()
        return hx.Response(200, json={"intent": "orders", "answer": "Livrée", "trace": []})

    url = "https://x.services.ai.azure.com/api/projects/p/agents/orchestrator/endpoint/protocols/invocations?api-version=v1"
    remote = main.RemoteOrchestrator(url, None, hx.MockTransport(handler))
    out = asyncio.run(remote.ainvoke({"customer_id": "C001", "question": "Où est CMD-100001 ?"},
                                     {"configurable": {"thread_id": "t1"}}))
    assert out["answer"] == "Livrée"
    assert seen["url"] == url and seen["auth"] == "Bearer jeton:https://ai.azure.com/.default"
    assert b'"thread_id":"t1"' in seen["body"].replace(b" ", b"")
