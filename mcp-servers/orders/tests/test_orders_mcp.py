import socket
import threading
import time

import anyio
import httpx2
import pytest
import uvicorn
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client

from orders_mcp import logic, server
from shopassist_domain import AccessDenied, NotFound

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


# --- Logique métier -------------------------------------------------------------------------

def test_client_voit_sa_commande():
    r = logic.get_order_status("C001", "cmd-100002", caller="C001", strict=True)
    assert r["status"] == "expédiée" and r["total"] == 249.00


def test_mode_strict_refuse_un_autre_client():
    with pytest.raises(AccessDenied):
        logic.get_order_status("C002", "CMD-100003", caller="C001", strict=True)


def test_mode_strict_refuse_sans_identite():
    with pytest.raises(AccessDenied):
        logic.list_orders("C001", caller=None, strict=True)


def test_commande_d_un_autre_client_est_introuvable_meme_en_mode_naif():
    with pytest.raises(NotFound):
        logic.get_order_status("C001", "CMD-100003", caller=None, strict=False)


def test_suivi_et_retard():
    r = logic.get_tracking("C001", "CMD-100002", caller="C001", strict=True, today="2026-10-12")
    assert r["carrier"] == "Chronopost" and r["delay_days"] == 4


def test_outil_naif_desactive_en_mode_strict():
    with pytest.raises(AccessDenied):
        logic.list_all_orders(caller="C001", strict=True)


# --- Protocole MCP en mémoire ---------------------------------------------------------------

async def test_liste_des_outils():
    async with Client(server.mcp) as c:
        names = {t.name for t in (await c.list_tools()).tools}
    assert {"list_orders", "get_order_status", "get_tracking", "check_stock",
            "update_delivery_contact"} <= names
    assert "list_all_orders" not in names            # absent en mode strict


# --- Bout en bout en HTTP, avec l'en-tête d'identité -----------------------------------------

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def http_url():
    port = _free_port()
    cfg = uvicorn.Config(server.app(), host="127.0.0.1", port=port, log_level="warning")
    srv = uvicorn.Server(cfg)
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(50):
        if srv.started:
            break
        time.sleep(0.1)
    yield f"http://127.0.0.1:{port}/mcp"
    srv.should_exit = True
    t.join(timeout=5)


async def _call(url: str, customer: str, tool: str, args: dict) -> str:
    http = httpx2.AsyncClient(headers={"x-customer-id": customer}, timeout=10)
    async with Client(streamable_http_client(url, http_client=http)) as c:
        res = await c.call_tool(tool, args)
    return res.content[0].text


async def test_http_identite_respectee(http_url):
    ok = await _call(http_url, "C001", "get_order_status", {"customer_id": "C001", "order_id": "CMD-100001"})
    assert "livrée" in ok
    refus = await _call(http_url, "C001", "get_order_status", {"customer_id": "C002", "order_id": "CMD-100003"})
    assert "Accès refusé" in refus
