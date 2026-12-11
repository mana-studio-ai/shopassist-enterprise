"""Module 10 : fédération sans clé (échanges de jetons simulés), disjoncteur et catalogue multi-cloud."""
import asyncio
import os
from pathlib import Path

import httpx
import pytest
import yaml

from shopassist_orchestrator import federation
from shopassist_orchestrator.graph import CircuitBreaker

ROOT = Path(__file__).parents[3]


def test_disjoncteur_s_ouvre_puis_se_referme():
    b = CircuitBreaker(failures=2, cooldown_s=30)
    assert b.record("refund", ok=False, now=0) == "closed"
    assert b.record("refund", ok=False, now=1) == "open"
    assert b.status("refund", now=10) == "open"          # pendant la période d'essai : aucun appel
    assert b.status("refund", now=31) == "half_open"     # un appel de test est autorisé
    assert b.record("refund", ok=True, now=32) == "closed"
    assert b.status("refund", now=33) == "closed"


def test_disjoncteur_rouvert_si_l_appel_de_test_echoue():
    b = CircuitBreaker(failures=2, cooldown_s=30)
    b.record("refund", ok=False, now=0)
    b.record("refund", ok=False, now=1)
    assert b.record("refund", ok=False, now=40) == "open"
    assert b.status("refund", now=50) == "open"


def test_catalogue_multicloud_sans_identifiant_en_clair():
    text = (ROOT / "config" / "agents.multicloud.yaml").read_text()
    agents = yaml.safe_load(text)["agents"]
    assert {a["cloud"] for a in agents.values()} == {"aws", "azure", "gcp"}
    assert {a["auth"] for a in agents.values()} == {"aws-sigv4", "entra-federated", "gcp-adk-wif", "gcp-wif"}
    assert all(a.get("timeout_s") for a in agents.values())
    assert not any(ch.isdigit() and len(ch) >= 12 for ch in text.split())


def test_echanges_de_jetons(monkeypatch):
    calls = []
    monkeypatch.setattr(federation, "aws_web_identity_token", lambda aud: calls.append(aud) or "jwt-aws")
    monkeypatch.setenv("AZURE_TENANT_ID", "t"), monkeypatch.setenv("AZURE_CLIENT_ID", "c")
    monkeypatch.setenv("GCP_WIF_PROVIDER", "projects/1/locations/global/workloadIdentityPools/aws-shopassist/providers/aws")
    monkeypatch.delenv("GCP_WIF_SERVICE_ACCOUNT", raising=False)
    federation._CACHE.clear()

    def fake_post(url, **kw):
        if "microsoftonline" in url:
            assert kw["data"]["client_assertion"] == "jwt-aws"
            return httpx.Response(200, json={"access_token": "jeton-entra", "expires_in": 3600}, request=httpx.Request("POST", url))
        assert kw["json"]["subjectToken"] == "jwt-aws"
        return httpx.Response(200, json={"access_token": "jeton-google", "expires_in": 3600}, request=httpx.Request("POST", url))

    monkeypatch.setattr(federation.httpx, "post", fake_post)
    assert federation.entra_token("https://ai.azure.com/.default") == "jeton-entra"
    assert federation.gcp_token() == "jeton-google"
    assert federation.gcp_token() == "jeton-google"          # mis en cache : pas de nouvel échange
    assert calls == ["api://AzureADTokenExchange",
                     "//iam.googleapis.com/projects/1/locations/global/workloadIdentityPools/aws-shopassist/providers/aws"]


def test_appel_refuse_ouvre_le_disjoncteur(monkeypatch, tmp_path):
    """Un agent qui refuse les appels (403) : deux échecs, puis plus aucun appel tant que le disjoncteur est ouvert."""
    from shopassist_orchestrator import graph
    catalog = tmp_path / "c.yaml"
    catalog.write_text("agents:\n  knowledge: { url: 'http://127.0.0.1:1', auth: none, timeout_s: 1 }\n")
    monkeypatch.setenv("AGENTS_CATALOG", str(catalog))
    monkeypatch.setattr(graph, "BREAKER", CircuitBreaker(failures=2, cooldown_s=60))
    state = {"customer_id": "C001", "question": "Politique de retour ?", "trace": []}
    first = asyncio.run(graph._ask("knowledge", "Politique de retour ?", state))
    second = asyncio.run(graph._ask("knowledge", "Politique de retour ?", state))
    third = asyncio.run(graph._ask("knowledge", "Politique de retour ?", state))
    assert (first["circuit"], second["circuit"], third["circuit"]) == ("closed", "open", "open")
    assert "non appelé" in third["error"]
