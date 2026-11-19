from analyst_agent.agent import build_graph
from analyst_agent.sandbox import run_code


def test_rapport_retards_par_transporteur():
    out = build_graph().invoke({"request": "Rapport des retards de livraison par transporteur"})
    assert "| DPD |" in out["report"] and "Retard moyen" in out["report"]


def test_bac_a_sable_sans_reseau():
    r = run_code("import socket\nsocket.create_connection(('example.com', 80))", {})
    assert not r["ok"] and "Accès réseau interdit" in r["error"]


def test_bac_a_sable_limite_de_temps():
    r = run_code("while True:\n    pass", {}, timeout_s=1)
    assert not r["ok"] and "Temps d'exécution dépassé" in r["error"]


def test_bac_a_sable_sans_variables_d_environnement():
    r = run_code("import os\nprint(len(os.environ))", {})
    assert r["ok"] and int(r["stdout"]) <= 2


def test_code_interpreter_agentcore(monkeypatch):
    """Module 4.8 : données écrites dans la session, code exécuté, graphique relu, session toujours fermée."""
    import base64
    from analyst_agent import sandbox
    calls = []

    class FakeCI:
        def start_code_interpreter_session(self, **kw):
            calls.append(("start", kw["codeInterpreterIdentifier"]))
            return {"sessionId": "s-1"}

        def invoke_code_interpreter(self, **kw):
            calls.append((kw["name"], kw["arguments"]))
            if kw["name"] == "executeCode":
                assert kw["arguments"]["code"].startswith("import json\nDATA = json.load(open('data.json'))")
                return {"stream": [{"result": {"structuredContent": {"stdout": "| DPD | 5 |", "exitCode": 0}}}]}
            if kw["name"] == "readFiles":
                return {"stream": [{"result": {"content": [{"type": "resource", "resource": {"blob": b"\x89PNG"}}]}}]}
            return {"stream": [{"result": {}}]}

        def stop_code_interpreter_session(self, **kw):
            calls.append(("stop", kw["sessionId"]))

    monkeypatch.setenv("CODE_INTERPRETER_ID", "shopassist_analyst-abc")
    out = sandbox.run_code_agentcore("print('ok')", {"orders": []}, client=FakeCI())
    assert out["ok"] and out["stdout"] == "| DPD | 5 |" and out["backend"] == "agentcore"
    assert base64.b64decode(out["chart_png_base64"]) == b"\x89PNG"
    assert [c[0] for c in calls] == ["start", "writeFiles", "executeCode", "readFiles", "stop"]


def test_reponse_avec_etape_d_execution():
    """La réponse A2A joint l'étape d'exécution (durée) ; en local, le bac à sable est un processus isolé."""
    import asyncio
    import httpx
    from a2a.client import ClientConfig, create_client
    from a2a.helpers.proto_helpers import new_text_message
    from a2a.types import Role, SendMessageRequest
    from google.protobuf.json_format import MessageToDict

    from analyst_agent import server

    async def run():
        http = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app(9004)), timeout=30)
        client = await create_client("http://127.0.0.1:9004", client_config=ClientConfig(httpx_client=http, streaming=False))
        data = {}
        async for ev in client.send_message(SendMessageRequest(message=new_text_message(
                "Rapport des retards par transporteur", role=Role.ROLE_USER))):
            if ev.HasField("message"):
                for p in ev.message.parts:
                    if p.HasField("data"):
                        data.update(MessageToDict(p.data))
        await http.aclose()
        return data

    data = asyncio.run(run())
    assert data["steps"][0]["step"] == "sandbox.execute" and data["steps"][0]["ok"] is True
    assert data["steps"][0]["duration_ms"] >= 0
