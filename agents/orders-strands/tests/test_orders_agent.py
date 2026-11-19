import os
import socket
import threading
import time

import httpx
import pytest
import uvicorn


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _serve(asgi_app, port):
    srv = uvicorn.Server(uvicorn.Config(asgi_app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=srv.run, daemon=True).start()
    for _ in range(100):
        if srv.started:
            return srv
        time.sleep(0.05)
    raise RuntimeError("serveur non démarré")


@pytest.fixture(scope="module")
def agent_url():
    from orders_mcp import server as mcp_server
    mcp_port, agent_port = _free_port(), _free_port()
    mcp_srv = _serve(mcp_server.app(), mcp_port)
    os.environ["TOOLS_GATEWAY_URL"] = f"http://127.0.0.1:{mcp_port}/mcp"
    os.environ["LLM_PROVIDER"] = "fake"
    from orders_agent import server, tools
    tools.MCP_URL = os.environ["TOOLS_GATEWAY_URL"]
    agent_srv = _serve(server.app(agent_port), agent_port)
    yield f"http://127.0.0.1:{agent_port}"
    agent_srv.should_exit = mcp_srv.should_exit = True


def _send(url: str, text: str, customer: str | None) -> str:
    body = {"jsonrpc": "2.0", "id": "1", "method": "message/send",
            "params": {"message": {"role": "user", "messageId": "m1", "kind": "message",
                                   "parts": [{"kind": "text", "text": text}]}}}
    headers = {"x-customer-id": customer} if customer else {}
    r = httpx.post(url + "/", json=body, headers=headers, timeout=30)
    r.raise_for_status()
    result = r.json()["result"]
    return " ".join(p.get("text", "") for a in result.get("artifacts", []) for p in a["parts"])


def test_agent_card(agent_url):
    card = httpx.get(agent_url + "/.well-known/agent-card.json").json()
    assert card["name"] == "Agent Commandes"
    assert card["protocolVersion"].startswith("0.3")
    assert {s["name"] for s in card["skills"]} >= {"get_order_status", "get_tracking"}
    assert card["capabilities"]["streaming"] is True
    assert card["securitySchemes"]["customerId"] == {"type": "apiKey", "in": "header", "name": "x-customer-id",
                                                      "description": "Identifiant du client authentifié (développement local)."}


def test_suivi_de_sa_commande(agent_url):
    out = _send(agent_url, "Où est le colis de la commande CMD-100002 du client C001 ?", "C001")
    assert "Chronopost" in out


def test_commande_d_un_autre_client_refusee(agent_url):
    out = _send(agent_url, "Statut de la commande CMD-100003 du client C002", "C001")
    assert "refusé" in out, out


def test_outils_prefixes_derriere_la_passerelle(monkeypatch):
    from orders_agent import tools
    monkeypatch.setattr(tools, "MCP_URL", "agentcore-gateway://shopassist-gateway")
    assert tools.tool_name("get_tracking") == "orders-tools___get_tracking"
    monkeypatch.setattr(tools, "MCP_URL", "http://localhost:8100/mcp")
    assert tools.tool_name("get_tracking") == "get_tracking"


def test_passerelle_avec_le_jeton_du_client(monkeypatch):
    """Module 5.1 : le jeton du client propagé par l'orchestrateur est présenté à la passerelle (Policy)."""
    from orders_agent import tools
    from shopassist_domain import agentcore
    monkeypatch.setattr(tools, "MCP_URL", "agentcore-gateway://shopassist-gateway")
    monkeypatch.setattr(agentcore, "resolve_gateway", lambda url: "https://passerelle.example/mcp")
    monkeypatch.setattr(agentcore, "gateway_token", lambda: "jeton-de-service")
    reset = agentcore.user_token.set("jeton-de-sarah")
    try:
        _, http = tools.mcp_client()
        assert http.headers["authorization"] == "Bearer jeton-de-sarah"
    finally:
        agentcore.user_token.reset(reset)
    _, http = tools.mcp_client()
    assert http.headers["authorization"] == "Bearer jeton-de-service"


def test_refus_policy_dans_la_trace(monkeypatch):
    """Module 5.2 : un refus de Policy (AuthorizeActionException) est noté dans l'appel d'outil."""
    import asyncio
    from orders_agent import tools

    async def denied(name, args):
        return {"result": "AuthorizeActionException - Tool Execution Denied: Tool call not allowed due to policy"}
    monkeypatch.setattr(tools, "_call_mcp", denied)
    calls = tools.tool_calls.set([])
    try:
        out = asyncio.run(tools._call("get_order_status", {"customer_id": "C002", "order_id": "CMD-100003"}))
        record = tools.tool_calls.get()[0]
    finally:
        tools.tool_calls.reset(calls)
    assert record["policy"] == "deny" and "refusé" in out["error"]


def test_refus_policy_en_erreur_jsonrpc_et_refus_du_serveur_mcp(monkeypatch):
    """ENFORCE : la passerelle répond par une erreur JSON-RPC (dans un ExceptionGroup) ; le serveur MCP, lui,
    renvoie une erreur d'identité. Les deux refus sont distingués dans la trace."""
    import asyncio
    from orders_agent import tools
    monkeypatch.setattr(tools, "MCP_URL", "agentcore-gateway://shopassist-gateway")

    async def enforce(name, args):
        raise ExceptionGroup("unhandled errors in a TaskGroup", [RuntimeError(
            "Tool Execution Denied: Tool call not allowed due to policy enforcement [No policy applies]")])

    async def mcp_refuse(name, args):
        return {"error": "Accès refusé : ce client n'est pas le client authentifié."}

    for fake, key in ((enforce, "policy"), (mcp_refuse, "refused_by")):
        monkeypatch.setattr(tools, "_call_mcp", fake)
        calls = tools.tool_calls.set([])
        try:
            out = asyncio.run(tools._call("get_order_status", {"customer_id": "C002", "order_id": "CMD-100003"}))
            record = tools.tool_calls.get()[0]
        finally:
            tools.tool_calls.reset(calls)
        assert key in record and "que les commandes du compte" in out["error"]
    assert record["refused_by"] == "mcp"
