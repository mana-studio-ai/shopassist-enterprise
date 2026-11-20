"""Hosted agents Foundry (module 6.4/6.5), sans compte cloud : chemins A2A de la passerelle, traduction A2A 1.0 -> 0.3,
client porté par les métadonnées, protocole « responses » du playground, corps texte de l'orchestrateur."""
import asyncio
import json

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from shopassist_domain import a2a_compat, agentcore, responses_api


def run(coro):
    return asyncio.run(coro)


def echo_app():
    """Serveur JSON-RPC factice : renvoie la méthode, les paramètres et l'en-tête client reçus."""
    async def rpc(request: Request):
        body = await request.json()
        return JSONResponse({"jsonrpc": "2.0", "id": body.get("id"), "result": {
            "kind": "task", "id": "t1", "contextId": "c1", "status": {"state": "completed"},
            "artifacts": [{"artifactId": "a1", "parts": [{"kind": "text", "text": json.dumps({
                "method": body["method"], "customer": request.headers.get("x-client-customer-id"),
                "role": body["params"].get("message", {}).get("role")})}]}]}})
    return Starlette(routes=[Route("/", rpc, methods=["POST"])])


async def post(app, path, payload, headers=None):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://agent") as c:
        return await c.post(path, json=payload, headers=headers or {})


def send_message(meta=None):
    msg = {"messageId": "m1", "role": "ROLE_USER", "parts": [{"text": "Statut de CMD-100001"}]}
    if meta:
        msg["metadata"] = meta
    return {"jsonrpc": "2.0", "id": "1", "method": "SendMessage", "params": {"message": msg}}


def test_chemins_a2a_de_la_passerelle():
    assert agentcore.foundry_a2a_path("/a2a") == "/"
    assert agentcore.foundry_a2a_path("/invocations/a2a") == "/"
    assert agentcore.foundry_a2a_path("/invocations/a2a/.well-known/agent-card.json") == "/.well-known/agent-card.json"
    assert agentcore.foundry_a2a_path("/a2ab") == "/a2ab" and agentcore.foundry_a2a_path("/") == "/"


def test_traduction_1_0_vers_0_3_et_retour():
    app = agentcore.PingMiddleware(a2a_compat.A2A10CompatMiddleware(echo_app()))
    r = run(post(app, "/a2a", send_message({"customer_id": "C001"})))
    task = r.json()["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    seen = json.loads(task["artifacts"][0]["parts"][0]["text"])
    assert seen == {"method": "message/send", "customer": "C001", "role": "user"}


def test_client_des_metadonnees_seulement_sur_les_chemins_foundry():
    app = agentcore.PingMiddleware(a2a_compat.A2A10CompatMiddleware(echo_app()))
    r = run(post(app, "/", send_message({"customer_id": "C001"})))       # chemin AWS / local : ignoré
    assert json.loads(r.json()["result"]["task"]["artifacts"][0]["parts"][0]["text"])["customer"] is None


def test_requete_0_3_inchangee():
    app = a2a_compat.A2A10CompatMiddleware(echo_app())
    payload = {"jsonrpc": "2.0", "id": "1", "method": "message/send",
               "params": {"message": {"kind": "message", "messageId": "m1", "role": "user",
                                      "parts": [{"kind": "text", "text": "Bonjour"}]}}}
    r = run(post(app, "/", payload))
    assert r.json()["result"]["kind"] == "task"                            # pas de conversion de la réponse


def test_responses_vers_a2a(monkeypatch):
    monkeypatch.setenv("PLAYGROUND_CUSTOMER_ID", "C001")
    app = agentcore.PingMiddleware(a2a_compat.A2A10CompatMiddleware(echo_app()))
    body = {"input": [{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Bonjour"}]}]}
    r = run(post(app, "/responses", body))
    out = r.json()
    assert out["object"] == "response" and out["status"] == "completed"
    seen = json.loads(out["output"][0]["content"][0]["text"])
    assert seen["method"] == "message/send" and seen["customer"] == "C001"


def test_responses_en_streaming():
    status, ctype, data = responses_api.reply("Bonjour", {"stream": True})
    events = [line.split(": ", 1)[1] for line in data.decode().splitlines() if line.startswith("event: ")]
    assert ctype == "text/event-stream"
    assert events[0] == "response.created" and events[-1] == "response.completed"
    assert "response.output_text.delta" in events


def test_texte_de_la_question_responses():
    assert responses_api.input_text({"input": "Où est mon colis ?"}) == "Où est mon colis ?"
    assert responses_api.input_text({"input": [{"role": "user", "content": "A"}, {"role": "assistant", "content": "B"},
                                               {"role": "user", "content": [{"type": "input_text", "text": "C"}]}]}) == "C"


def test_orchestrateur_corps_texte(monkeypatch):
    from shopassist_orchestrator import server
    transport = httpx.ASGITransport(app=server.app)

    async def call(path, **kw):
        async with httpx.AsyncClient(transport=transport, base_url="http://o") as c:
            return await c.post(path, **kw)

    missing = run(call("/invocations", content="Bonjour"))        # sans client : 400 avant tout appel au graphe
    assert missing.status_code == 400 and "x-client-customer-id" in missing.json()["error"]

    async def fake_invoke(body):
        return JSONResponse({"thread_id": body.get("thread_id"), "answer": f"{body['customer_id']}:{body['question']}"})

    monkeypatch.setattr(server, "_invoke", fake_invoke)
    plain = run(call("/invocations", content="Bonjour", headers={"x-client-customer-id": "C002"}))
    assert plain.json()["answer"] == "C002:Bonjour"
    resp = run(call("/responses", json={"input": "Bonjour", "conversation": "conv1"},
                    headers={"x-client-customer-id": "C001"}))
    assert resp.json()["output"][0]["content"][0]["text"] == "C001:Bonjour"
    assert resp.json()["conversation"] == {"id": "conv1"}


def test_toolbox_nom_des_outils_et_controle_du_client():
    from shopassist_domain import foundry
    assert foundry.is_toolbox_url("https://x.services.ai.azure.com/api/projects/p/toolboxes/shopassist-tools/mcp?api-version=v1")
    assert not foundry.is_toolbox_url("http://localhost:8100/mcp") and not foundry.is_toolbox_url("")
    names = ["orders-mcp.get_order_status", "orders-mcp.get_tracking", "shopassist-search.search"]
    assert foundry.toolbox_tool(names, "get_tracking") == "orders-mcp.get_tracking"
    assert foundry.toolbox_tool(names, "inconnu") == "inconnu"
    assert foundry.caller_check({"customer_id": "C001", "order_id": "CMD-1"}, "C001") is None
    assert foundry.caller_check({"customer_id": "C002"}, "C001") == foundry.OWN_CUSTOMER_ONLY
    assert foundry.caller_check({"customer_id": "C001"}, None) == foundry.NO_CUSTOMER
    assert foundry.caller_check({"sku": "CASQ-200"}, None) is None          # outil sans client (stock)


def test_memoire_foundry(monkeypatch):
    from shopassist_domain import foundry
    from shopassist_orchestrator import memory
    monkeypatch.delenv("AGENTCORE_MEMORY_ID", raising=False)
    monkeypatch.setenv("MEMORY_STORE_NAME", "shopassist-memory")
    monkeypatch.setenv("FOUNDRY_PROJECT_ENDPOINT", "https://x.services.ai.azure.com/api/projects/p")
    monkeypatch.setattr(foundry, "token", lambda scope=None: "jeton")
    sent = []

    class Resp:
        def __init__(self, data):
            self.data, self.content = data, b"x"

        def raise_for_status(self):
            pass

        def json(self):
            return self.data

    def fake_post(url, json=None, timeout=None, headers=None):
        sent.append((url, json))
        if url.endswith(":search_memories?api-version=2025-11-15-preview"):
            return Resp({"memories": [
                {"memory_item": {"kind": "user_profile", "content": "Préfère être livrée en point relais"}},
                {"memory_item": {"kind": "chat_summary", "content": "A demandé un remboursement validé"}},   # écarté
                {"memory_item": {"kind": "chat_summary", "content": "Commande d'un casque CASQ-200"}}]})
        return Resp({"update_id": "u1"})

    import httpx
    monkeypatch.setattr(httpx, "post", fake_post)
    counts = {}
    found = memory.retrieve("C001", "Où est mon colis ?", None, counts)
    assert found == ["Préfère être livrée en point relais", "Commande d'un casque CASQ-200"]
    assert counts == {"preferences": 1, "facts": 1}
    assert sent[0][1]["scope"] == "C001" and sent[0][1]["items"][0]["content"][0]["text"] == "Où est mon colis ?"
    assert memory.store("C001", "s1", "Je préfère le point relais") is True
    assert sent[-1][0].endswith("/memory_stores/shopassist-memory:update_memories?api-version=2025-11-15-preview")
    assert sent[-1][1]["update_delay"] == 0


def test_nouvelle_tentative_au_reveil_lecture_seule(monkeypatch):
    """Premier appel en échec (hosted agent qui se réveille) : une nouvelle tentative pour orders, jamais pour refund."""
    from shopassist_orchestrator import graph
    from shopassist_orchestrator.a2a_client import AgentUnavailable
    calls = []

    async def flaky(url, text, customer_id, auth=None):
        calls.append(url)
        if len(calls) == 1:
            raise AgentUnavailable("l'agent a échoué : Agent execution failed")
        return {"text": "Votre commande est livrée.", "latency_ms": 1}

    monkeypatch.setattr(graph, "call_agent", flaky)
    monkeypatch.setattr(graph, "load_catalog", lambda: {"orders": {"url": "http://o"}, "refund": {"url": "http://r"}})
    res = run(graph._ask("orders", "Où en est CMD-100001 ?", {"customer_id": "C001"}))
    assert res["ok"] and len(calls) == 2
    calls.clear()
    res = run(graph._ask("refund", "Remboursez CMD-100001", {"customer_id": "C001"}))
    assert not res["ok"] and len(calls) == 1
