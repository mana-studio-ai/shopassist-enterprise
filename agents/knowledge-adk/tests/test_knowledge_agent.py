import asyncio
import os
import socket
import threading
import time

import httpx
import pytest
import uvicorn

os.environ.setdefault("LLM_PROVIDER", "fake")


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def agent_url():
    from knowledge_agent import server
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(server.app(port), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=srv.run, daemon=True).start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True


def test_recherche_locale():
    from knowledge_agent.agent import search_knowledge
    r = search_knowledge("Combien de jours pour retourner un produit ?")["results"]
    top2 = r[:2]
    assert all(x["source"] == "politique-retour.md" for x in top2)
    assert any("30 jours" in x["text"] for x in top2)


async def _ask(url, text):
    from a2a.client import ClientConfig, create_client
    from a2a.helpers.proto_helpers import get_artifact_text, get_message_text, new_text_message
    from a2a.types import Role, SendMessageRequest
    client = await create_client(url, client_config=ClientConfig(httpx_client=httpx.AsyncClient(timeout=20),
                                                                 streaming=False))
    out = []
    async for ev in client.send_message(SendMessageRequest(message=new_text_message(text, role=Role.ROLE_USER))):
        if ev.HasField("message"):
            out.append(get_message_text(ev.message))
        elif ev.HasField("task"):
            agent_msgs = [m for m in ev.task.history if m.role == Role.ROLE_AGENT]
            out += [get_artifact_text(a) for a in ev.task.artifacts] or (
                [get_message_text(agent_msgs[-1])] if agent_msgs else [])
    return " ".join(out)


def test_reponse_a2a_avec_source(agent_url):
    out = asyncio.run(_ask(agent_url, "Quelle est la durée de la garantie ?"))
    assert "2 ans" in out and "garantie.md" in out


def test_sujet_inconnu(agent_url):
    out = asyncio.run(_ask(agent_url, "Livrez-vous sur la Lune ?"))
    assert "pas trouvé" in out


def test_recherche_dans_la_knowledge_base(monkeypatch):
    """KNOWLEDGE_BACKEND=bedrock-kb : API Retrieve de la Knowledge Base, extraits avec le document source."""
    from knowledge_agent import agent
    asked = {}

    class FakeRuntime:
        def retrieve(self, **kw):
            asked.update(kw)
            return {"retrievalResults": [{"content": {"text": "Vous disposez de 30 jours pour retourner un article."},
                                          "location": {"type": "S3", "s3Location": {"uri": "s3://kb-docs/politique-retour.md"}},
                                          "score": 0.81234}]}

    monkeypatch.setenv("KNOWLEDGE_BACKEND", "bedrock-kb")
    monkeypatch.setenv("KNOWLEDGE_BASE_ID", "KB123")
    import boto3
    monkeypatch.setattr(boto3, "client", lambda *a, **k: FakeRuntime())
    out = agent.search_knowledge("politique de retour")
    assert asked["knowledgeBaseId"] == "KB123" and asked["retrievalQuery"] == {"text": "politique de retour"}
    assert out["backend"] == "bedrock-kb"
    assert out["results"] == [{"source": "politique-retour.md", "section": "",
                               "text": "Vous disposez de 30 jours pour retourner un article.", "score": 0.812}]
    monkeypatch.setenv("KNOWLEDGE_BACKEND", "local")
    assert any(r["source"] == "politique-retour.md" for r in agent.search_knowledge("politique de retour")["results"])


def test_recherche_foundry_iq(monkeypatch):
    import json
    from knowledge_agent.agent import search_foundry_iq
    monkeypatch.setenv("SEARCH_ENDPOINT", "https://search.example")
    seen = {}

    def post(url, body):
        seen["url"] = url
        return {"response": [{"content": [{"text": json.dumps([{"ref_id": 0, "title": "Politique de retour",
                                                                "content": "30 jours après la livraison."}])}]}],
                "references": [{"id": "0", "docKey": "politique-retour", "rerankerScore": 3.2}]}
    out = search_foundry_iq("délai de retour", post=post)
    assert seen["url"].startswith("https://search.example/knowledgebases('shopassist-kb')/retrieve")
    assert out == [{"source": "politique-retour.md", "section": "Politique de retour",
                    "text": "30 jours après la livraison.", "score": 3.2}]
