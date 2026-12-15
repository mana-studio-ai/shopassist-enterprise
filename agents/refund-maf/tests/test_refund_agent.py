import asyncio
import json
import os
import socket
import threading
import time

import httpx
import pytest
import uvicorn


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _serve(asgi, port):
    srv = uvicorn.Server(uvicorn.Config(asgi, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=srv.run, daemon=True).start()
    for _ in range(100):
        if srv.started:
            return srv
        time.sleep(0.05)
    raise RuntimeError("serveur non démarré")


@pytest.fixture(scope="module")
def agent_url():
    from orders_mcp import server as mcp_server
    mcp_port, port = _free_port(), _free_port()
    m = _serve(mcp_server.app(), mcp_port)
    os.environ["LLM_PROVIDER"] = "fake"
    from refund_agent import agent, server
    agent.MCP_URL = f"http://127.0.0.1:{mcp_port}/mcp"
    a = _serve(server.app(port), port)
    yield f"http://127.0.0.1:{port}"
    m.should_exit = a.should_exit = True


async def _ask(url, text, customer):
    from a2a.client import ClientConfig, create_client
    from a2a.helpers.proto_helpers import get_artifact_text, get_message_text, new_text_message
    from a2a.types import Role, SendMessageRequest
    http = httpx.AsyncClient(headers={"x-customer-id": customer}, timeout=20)
    client = await create_client(url, client_config=ClientConfig(httpx_client=http, streaming=False))
    out = []
    async for ev in client.send_message(SendMessageRequest(message=new_text_message(text, role=Role.ROLE_USER))):
        if ev.HasField("message"):
            out.append(get_message_text(ev.message))
        elif ev.HasField("task"):
            agent_msgs = [m for m in ev.task.history if m.role == Role.ROLE_AGENT]
            out += [get_artifact_text(a) for a in ev.task.artifacts] or [get_message_text(agent_msgs[-1])]
    return " ".join(out)


def test_carte_a2a_v1(agent_url):
    card = httpx.get(agent_url + "/.well-known/agent-card.json").json()
    assert card["name"] == "Agent Remboursement"
    assert card["supportedInterfaces"][0]["protocolVersion"] == "1.0"


def test_validation_requise_au_dessus_du_seuil(agent_url):
    out = asyncio.run(_ask(agent_url, "Rembourser CMD-100002 (client C001), colis en retard", "C001"))
    data = json.loads(out[out.index("{"):])
    assert data["decision"] == "needs_approval" and data["amount"] == 249.0


def test_remboursement_automatique_sous_le_seuil(agent_url):
    out = asyncio.run(_ask(agent_url, "Rembourser CMD-100001 (client C001), défectueux", "C001"))
    assert '"auto_approved"' in out


def test_autre_client_rejete(agent_url):
    out = asyncio.run(_ask(agent_url, "Rembourser CMD-100003 (client C002)", "C001"))
    assert '"rejected"' in out


def test_sans_en_tete_de_version_comme_sur_agentcore(agent_url):
    """AgentCore ne transmet pas l'en-tête A2A-Version : le serveur 1.0 doit quand même répondre en 1.0."""
    from a2a.client import ClientConfig, create_client
    from a2a.helpers.proto_helpers import get_message_text, new_text_message
    from a2a.types import Role, SendMessageRequest

    async def strip_version(request):
        assert "a2a-version" in request.headers           # le client l'envoie…
        del request.headers["a2a-version"]                 # … et AgentCore le retire

    async def run():
        http = httpx.AsyncClient(headers={"x-customer-id": "C001"}, timeout=20,
                                 event_hooks={"request": [strip_version]})
        client = await create_client(agent_url, client_config=ClientConfig(httpx_client=http, streaming=False))
        out = []
        async for ev in client.send_message(SendMessageRequest(message=new_text_message(
                "Rembourser CMD-100001 (client C001), défectueux", role=Role.ROLE_USER))):
            if ev.HasField("task"):
                out += [get_message_text(m) for m in ev.task.history if m.role == Role.ROLE_AGENT]
        await http.aclose()
        return " ".join(out)

    assert '"auto_approved"' in asyncio.run(run())
