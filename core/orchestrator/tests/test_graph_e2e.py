"""Test de bout en bout : orchestrateur (A2A 1.x) → agent Commandes Strands (A2A 0.3) → serveur MCP.

Chaque composant tourne dans son propre environnement virtuel, comme en production.
"""
import os
import socket
import subprocess
import time
from pathlib import Path

import httpx
import pytest
import yaml
from langgraph.types import Command

ROOT = Path(__file__).parents[3]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start(component: str, module: str, port: int, env: dict) -> subprocess.Popen:
    python = ROOT / component / ".venv" / "bin" / "python"
    if not python.exists():
        pytest.skip(f"environnement de {component} absent (lancer make install)")
    return subprocess.Popen([str(python), "-m", module], cwd=ROOT / component,
                            env={**os.environ, **env, "PORT": str(port)},
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _wait(url: str):
    for _ in range(100):
        try:
            httpx.get(url, timeout=1)
            return
        except httpx.HTTPError:
            time.sleep(0.1)
    raise RuntimeError(f"{url} ne répond pas")


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    mcp_port, orders_port, refund_port, knowledge_port, analyst_port = (_free_port() for _ in range(5))
    procs = [_start("mcp-servers/orders", "orders_mcp.server", mcp_port, {})]
    procs.append(_start("agents/orders-strands", "orders_agent.server", orders_port, {
        "LLM_PROVIDER": "fake", "TOOLS_GATEWAY_URL": f"http://127.0.0.1:{mcp_port}/mcp",
        "PUBLIC_URL": f"http://127.0.0.1:{orders_port}/"}))
    procs.append(_start("agents/refund-maf", "refund_agent.server", refund_port, {
        "LLM_PROVIDER": "fake", "TOOLS_GATEWAY_URL": f"http://127.0.0.1:{mcp_port}/mcp",
        "PUBLIC_URL": f"http://127.0.0.1:{refund_port}/"}))
    procs.append(_start("agents/knowledge-adk", "knowledge_agent.server", knowledge_port, {"LLM_PROVIDER": "fake"}))
    procs.append(_start("agents/analyst", "analyst_agent.server", analyst_port, {}))
    _wait(f"http://127.0.0.1:{orders_port}/.well-known/agent-card.json")
    _wait(f"http://127.0.0.1:{analyst_port}/.well-known/agent-card.json")
    _wait(f"http://127.0.0.1:{knowledge_port}/.well-known/agent-card.json")
    _wait(f"http://127.0.0.1:{refund_port}/.well-known/agent-card.json")
    catalog = tmp_path_factory.mktemp("cfg") / "agents.yaml"
    catalog.write_text(yaml.safe_dump({"agents": {
        "orders": {"url": f"http://127.0.0.1:{orders_port}", "protocol": "0.3"},
        "refund": {"url": f"http://127.0.0.1:{refund_port}", "protocol": "1.0"},
        "knowledge": {"url": f"http://127.0.0.1:{knowledge_port}", "protocol": "1.0"},
        "analyst": {"url": f"http://127.0.0.1:{analyst_port}", "protocol": "1.0"},
    }}))
    os.environ["AGENTS_CATALOG"] = str(catalog)
    yield
    for p in procs:
        p.terminate()


@pytest.fixture
def graph():
    from shopassist_orchestrator.graph import build_graph
    return build_graph()


async def test_suivi_de_colis(stack, graph):
    cfg = {"configurable": {"thread_id": "t-suivi"}}
    out = await graph.ainvoke({"customer_id": "C001", "question": "Où est mon colis CMD-100002 ?"}, cfg)
    assert out["intent"] == "orders" and "Chronopost" in out["answer"]


async def test_remboursement_avec_validation_humaine(stack, graph):
    cfg = {"configurable": {"thread_id": "t-remb"}}
    out = await graph.ainvoke({"customer_id": "C001",
                               "question": "Je veux être remboursée de ma commande CMD-100002"}, cfg)
    pending = out["__interrupt__"][0].value
    assert pending["type"] == "refund_approval" and pending["amount"] == 249.00
    out = await graph.ainvoke(Command(resume={"approved": True}), cfg)
    assert "249.00 €" in out["answer"] and out["refund"]["status"] == "approved"


async def test_remboursement_sous_le_seuil_sans_validation(stack, graph):
    cfg = {"configurable": {"thread_id": "t-auto"}}
    out = await graph.ainvoke({"customer_id": "C001",
                               "question": "Remboursement de CMD-100001, produit défectueux"}, cfg)
    assert "__interrupt__" not in out and out["refund"]["status"] == "approved"


async def test_commande_d_un_autre_client(stack, graph):
    cfg = {"configurable": {"thread_id": "t-autre"}}
    out = await graph.ainvoke({"customer_id": "C001",
                               "question": "Je veux être remboursée de CMD-100003"}, cfg)
    assert "ne trouve pas" in out["answer"]


async def test_question_de_politique_avec_source(stack, graph):
    cfg = {"configurable": {"thread_id": "t-garantie"}}
    out = await graph.ainvoke({"customer_id": "C001", "question": "Quelle est la durée de la garantie ?"}, cfg)
    assert out["intent"] == "knowledge" and "2 ans" in out["answer"] and "garantie.md" in out["answer"]


async def test_rapport_analyste(stack, graph):
    cfg = {"configurable": {"thread_id": "t-rapport"}}
    out = await graph.ainvoke({"customer_id": "OPS", "question": "Rapport des retards par transporteur"}, cfg)
    assert out["intent"] == "analyst" and "| DPD |" in out["answer"]


async def test_agent_indisponible_mode_degrade(stack, graph, monkeypatch):
    from shopassist_orchestrator import graph as g
    catalog = g.load_catalog()
    catalog["analyst"]["url"] = "http://127.0.0.1:1"
    monkeypatch.setattr(g, "load_catalog", lambda: catalog)
    out = await graph.ainvoke({"customer_id": "OPS", "question": "Rapport des ventes"},
                              {"configurable": {"thread_id": "t-panne"}})
    assert "momentanément indisponible" in out["answer"]


async def test_deux_tours_dans_la_meme_conversation(stack, graph):
    """Le deuxième tour ne reprend pas la réponse du premier (état conservé par le checkpointer)."""
    cfg = {"configurable": {"thread_id": "t-deux-tours"}}
    first = await graph.ainvoke({"customer_id": "C001", "question": "Remboursez CMD-100001, produit défectueux"}, cfg)
    second = await graph.ainvoke({"customer_id": "C001", "question": "Où est mon colis CMD-100002 ?"}, cfg)
    assert "89.90 €" in first["answer"] and "Chronopost" in second["answer"]
