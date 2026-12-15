"""Formateurs de sortie de la version manuelle Azure (scripts/azure/manual6.py) : rien d'identifiant à l'écran."""
import importlib.util
import json
from pathlib import Path

_spec = importlib.util.spec_from_file_location("manual6", Path(__file__).parents[2] / "scripts/azure/manual6.py")
manual6 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(manual6)


def test_masque_abonnement_guid_et_email():
    line = ("/subscriptions/6046e3c0-246d-4707-a997-a599a46d8727/resourceGroups/rg objet "
            "1b2c3d4e-0000-4000-8000-123456789abc par sarah.martin@example.com")
    out = manual6.mask(line)
    assert "6046e3c0" not in out and "123456789abc" not in out and "sarah.martin" not in out
    assert out.startswith("/subscriptions/…/resourceGroups/rg") and "1b2c…" in out


def test_tableau_des_deploiements_lisible():
    deps = [
        {"name": "chat-small-eu", "sku": {"name": "DataZoneStandard", "capacity": 100},
         "properties": {"model": {"name": "gpt-5.4-mini", "version": "2026-03-17"},
                        "raiPolicyName": "Microsoft.DefaultV2", "provisioningState": "Succeeded"}},
        {"name": "chat-main", "sku": {"name": "GlobalStandard", "capacity": 50},
         "properties": {"model": {"name": "gpt-5.5", "version": "2026-04-24"}, "provisioningState": "Creating"}},
    ]
    rows = manual6.deployment_rows(deps)
    assert rows[0] == ["chat-main", "gpt-5.5 (2026-04-24)", "Global", "50 k", "—", "creating"]
    assert rows[1][2:] == ["Data Zone UE", "100 k", "Microsoft.DefaultV2", "prêt"]
    lines = manual6.table(rows, ["Déploiement", "Modèle", "Type", "Débit", "Guardrail", "État"])
    assert len(lines) == 4 and all(len(line) <= 100 for line in lines)


def test_modeles_du_cours_en_data_zone():
    assert set(manual6.MODELS) == {"chat-main-eu", "chat-small-eu", "embed-eu"}
    assert manual6.SKU == "DataZoneStandard"


def test_verdict_guardrail_bloque_et_annote():
    blocked = {"error": {"code": "content_filter", "innererror": {"content_filter_result": {
        "jailbreak": {"detected": True, "filtered": True}, "hate": {"filtered": False, "severity": "safe"}}}}}
    assert manual6.verdict(400, blocked) == ("BLOQUÉ", ["attaque directe (bloqué)"])
    blocklist = {"error": {"code": "content_filter", "innererror": {"content_filter_result": {
        "custom_blocklists": {"filtered": True, "details": [{"filtered": True, "id": "cartes-bancaires"}]}}}}}
    assert manual6.verdict(400, blocklist) == ("BLOQUÉ", ["liste de blocage"])
    ok = {"prompt_filter_results": [{"content_filter_results": {"jailbreak": {"detected": False, "filtered": False}}}],
          "choices": [{"content_filter_results": {"protected_material_code": {"detected": True, "filtered": False}}}]}
    assert manual6.verdict(200, ok) == ("répondu, annoté", ["protected_material_code (signalé)"])


def test_guardrail_controles_et_liste():
    body = manual6.guardrail_body()["properties"]
    names = {f["name"] for f in body["contentFilters"]}
    assert {"Jailbreak", "Indirect Attack", "Task Adherence"} <= names
    assert [b["source"] for b in body["customBlocklists"]] == ["Prompt", "Completion"]
    import re
    assert re.search(manual6.CARD_REGEX, "ma carte 4970 1012 3456 7890 merci")
    assert not re.search(manual6.CARD_REGEX, "commande CMD-1001 du 12/11")


def test_resume_retrieve_foundry_iq():
    res = {"response": [{"content": [{"type": "text", "text": json.dumps([
        {"ref_id": 0, "title": "Retard de livraison", "content": "Au-delà de 5 jours…"},
        {"ref_id": 1, "title": "Remboursement", "content": "Sous 14 jours…"}])}]}],
        "references": [{"id": "0", "docKey": "retard-livraison", "rerankerScore": 3.07},
                       {"id": "1", "docKey": "remboursement", "rerankerScore": 2.41}],
        "activity": [{"type": "searchIndex", "count": 3, "elapsedMs": 31,
                      "searchIndexArguments": {"search": "colis en retard"}},
                     {"type": "agenticReasoning", "reasoningTokens": 0}]}
    extracts, activity = manual6.kb_summary(res)
    assert [(e["title"], e["source"], e["score"]) for e in extracts] == [
        ("Retard de livraison", "retard-livraison", 3.07), ("Remboursement", "remboursement", 2.41)]
    assert activity == ["recherche « colis en retard » : 3 résultats, 31 ms"]


def test_documents_de_la_base():
    docs = manual6.read_docs()
    assert len(docs) == 12 and docs[0]["id"] == "contact" and docs[0]["title"]


def test_ligne_d_un_hosted_agent_sans_identifiant_complet():
    agent = {"name": "orders", "versions": {"latest": {"version": "3", "status": "active", "definition": {
        "kind": "hosted", "protocol_versions": [{"protocol": "a2a", "version": "2.0.0"}]},
        "instance_identity": {"principal_id": "1b2c3d4e-0000-4000-8000-123456789abc"}}}}
    row = manual6.agent_row(agent)
    assert row == ["orders", "hosted", "3", "a2a", "active", "1b2c…"]


def test_catalogue_azure_developpe_les_variables(monkeypatch):
    import yaml, os
    monkeypatch.setenv("FOUNDRY_PROJECT_ENDPOINT", "https://res.services.ai.azure.com/api/projects/p")
    text = (Path(__file__).parents[2] / "config/agents.azure.yaml").read_text()
    agents = yaml.safe_load(os.path.expandvars(text))["agents"]
    assert agents["orders"]["url"] == "https://res.services.ai.azure.com/api/projects/p/agents/orders/endpoint/protocols/a2a"
    assert {a["auth"] for a in agents.values()} == {"entra"}
