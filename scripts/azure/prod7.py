"""Module 7 : Azure en production (identités, passerelle IA, réseau privé, traces, évaluations, coûts).

    make azure-rbac            # 7.1 rôles réellement attribués, par identité (agents, projet, API, MCP)
    make azure-rbac-check      # 7.1 trois accès refusés : anonyme, mauvais jeton Entra, client d'un autre client
    make azure-apim-up         # 7.2 💶 API Management Basic v2 (≈ 0,24 €/h) devant les modèles, quota de jetons
    make azure-gateway-ask     # 7.2 un appel par la passerelle : statut, jetons, quota restant
    make azure-gateway-flood   # 7.2 appels en rafale jusqu'au 429 (quota de jetons par agent)
    make azure-apim-cost       # 7.2 durée de vie de l'instance et coût réel au tarif horaire
    make azure-apim-down       # 7.2 supprime l'instance (et la purge)
    make azure-kv-up           # 7.3 Key Vault Standard (RBAC), secret du transporteur lu depuis .env, jamais affiché
    make azure-pe-up           # 7.3 💶 VNet + Private Endpoint du Key Vault (≈ 0,01 €/h) + zone DNS privée, accès public coupé
    make azure-pe-check        # 7.3 résolution DNS et accès depuis le poste (hors VNet) : refusé
    make azure-pe-down         # 7.3 supprime Private Endpoint, zone DNS, VNet et Key Vault (purge)
    make azure-tracing         # 7.4 Application Insights relié au projet Foundry (connexion AppInsights)
    make azure-eval            # 7.5 Foundry Evaluations sur le jeu de référence (réponses de l'orchestrateur)
    make azure-tags            # 7.7 étiquette Project=shopassist sur les groupes et toutes les ressources
    make azure-costs           # 7.7 coûts du mois filtrés sur Project=shopassist, par service, et budget
    make azure-destroy-manual CONFIRM=oui   # 7.6/7.7 supprime les deux groupes, purge les noms, remet azd à zéro
    make azure-tf-plan         # 7.6 terraform plan de infra/envs/azure, résumé par type de ressource
    make azure-tf-apply        # 7.6 💶 applique le plan enregistré, une ligne par ressource créée
    make azure-tf-destroy CONFIRM=oui       # 7.7 terraform destroy, une ligne par ressource détruite

Sorties ≤ 28 lignes, sans GUID, ID d'abonnement, e-mail, clé ni traceId. Aucune trace Python : message court.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[1] / "cloud"))
import manual6  # noqa: E402
from manual6 import ACCOUNT, PROJECT, RG, az, mask, say, table  # noqa: E402

ROOT = Path(__file__).parents[2]
LOCATION = os.getenv("AZURE_LOCATION", "swedencentral")
AZD_RG = "rg-shopassist-dev-foundry"
TAGS = {"Project": "shopassist", "Environment": "dev"}

# Tarifs de détail relevés le 21/11/2026 (prices.azure.com, EUR, swedencentral)
APIM_SKU, APIM_EUR_H = "BasicV2", 0.2424     # Developer 0,059 €/h mais 30 à 45 min de création ; Consumption : pas de llm-token-limit
# az apim create ne connaît pas les niveaux v2 (CLI 2.93) : création et lecture par l'API ARM.
PE_EUR_H, DNS_ZONE_EUR_MONTH = 0.009, 0.45


def sub_hash(n: int) -> str:
    return hashlib.sha1(az("account", "show", "--query", "id").encode()).hexdigest()[:n]


def account_id() -> str:
    return az("cognitiveservices", "account", "show", "-n", ACCOUNT, "-g", RG, "--query", "id")


def short_scope(scope: str) -> str:
    """/subscriptions/…/resourceGroups/rg/providers/…/accounts/x/projects/y → « projet y »."""
    parts = scope.rstrip("/").split("/")
    kinds = {"accounts": "ressource", "projects": "projet", "searchServices": "AI Search", "registries": "registre",
             "storageAccounts": "stockage", "vaults": "Key Vault", "resourceGroups": "groupe"}
    for i in range(len(parts) - 2, 0, -1):
        if parts[i] in kinds:
            return f"{kinds[parts[i]]} {parts[i + 1]}"
    return "abonnement"


def ai_token() -> str:
    return az("account", "get-access-token", "--resource", "https://ai.azure.com", "--query", "accessToken")


# --- 7.1 Identités et RBAC ----------------------------------------------------------------------------
def identities() -> list[tuple[str, str]]:
    out = []
    for name in manual6.AGENT_NAMES:
        try:
            out.append((f"agent {name}", manual6.agent_principal(name)))
        except SystemExit:
            out.append((f"agent {name}", ""))
    out.append(("projet Foundry", az("resource", "show", "--ids", f"{account_id()}/projects/{PROJECT}",
                                      "--query", "identity.principalId")))
    for app in ("shopassist-api", "orders-mcp"):
        out.append((f"app {app}", az("containerapp", "show", "-n", app, "-g", RG, "--query", "identity.principalId",
                                     check=False) or ""))
    return out


def rbac(_a) -> None:
    rows = []
    for label, principal in identities():
        if not principal:
            rows.append([label, "(pas d'identité : non déployé)", ""])
            continue
        roles = az("role", "assignment", "list", "--assignee", principal, "--all",
                   "--query", "[].{r:roleDefinitionName,s:scope}") or []
        for i, r in enumerate(sorted(roles, key=lambda r: r["r"]) or [{"r": "aucun rôle", "s": ""}]):
            rows.append([label if i == 0 else "", r["r"], short_scope(r["s"]) if r["s"] else ""])
    say("Identités Entra de ShopAssist et rôles attribués (portée la plus étroite possible) :")
    for line in table(rows, ["Identité", "Rôle", "Portée"]):
        say(line)


def rbac_check(_a) -> None:
    from agentcore_ask import ask_orchestrator, plain
    fqdn = az("containerapp", "show", "-n", "orders-mcp", "-g", RG, "--query", "properties.configuration.ingress.fqdn")
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    hdr = {"Accept": "application/json, text/event-stream"}
    say("1. Serveur MCP Commandes appelé sans jeton")
    try:
        r = httpx.post(f"https://{fqdn}/mcp", json=call, headers=hdr, timeout=180)
        say(f"   → HTTP {r.status_code} ({'refusé' if r.status_code in (401, 403) else 'inattendu'})")
        say("2. Même appel avec un jeton Entra valide, mais émis pour Foundry (autre audience)")
        r = httpx.post(f"https://{fqdn}/mcp", json=call, timeout=60,
                       headers={**hdr, "Authorization": f"Bearer {ai_token()}"})
        say(f"   → HTTP {r.status_code} ({'refusé : seul le projet Foundry, avec la bonne audience' if r.status_code in (401, 403) else 'inattendu'})")
    except httpx.HTTPError as exc:
        raise SystemExit(f"   serveur MCP : pas de réponse ({type(exc).__name__}), relancer dans 1 min")
    say("3. Sarah Martin (C001) demande la commande de Karim Benali (CMD-100003)")
    url = f"{manual6.project_endpoint()}/agents/orchestrator/endpoint/protocols/invocations?api-version=v1"
    try:
        with httpx.Client(timeout=300, headers={"Authorization": f"Bearer {ai_token()}"}) as http:
            answer, line, _ = ask_orchestrator(http, url, "C001", "Où en est la commande CMD-100003 ?",
                                               f"rbac-{int(time.time())}")
    except httpx.HTTPError as exc:
        raise SystemExit(f"   orchestrateur : {type(exc).__name__}")
    first = (manual6.readable_lines(plain(answer).strip() or "(pas de réponse)", indent="   ") or [""])
    for text in first[:3]:
        say(text)
    say(f"   [{line}]")


# --- 7.2 API Management, passerelle IA ------------------------------------------------------------------
def apim_name() -> str:
    return f"apim-shopassist-{sub_hash(6)}"


def apim_url(path: str = "", api: str = "2024-05-01") -> str:
    sub = az("account", "show", "--query", "id")
    return (f"https://management.azure.com/subscriptions/{sub}/resourceGroups/{RG}/providers/"
            f"Microsoft.ApiManagement/service/{apim_name()}{path}?api-version={api}")


def apim_rest(method: str, path: str, body: dict | None = None, check: bool = True):
    args = ["rest", "--method", method, "--url", apim_url(path)]
    if body is not None:
        args += ["--body", json.dumps(body), "--headers", "Content-Type=application/json"]
    return az(*args, check=check)


AGENT_PRODUCTS = {"orders": 3000, "analyst": 600}     # jetons par minute et par agent (démo)


def apim_get(check: bool = False) -> dict | None:
    return apim_rest("get", "", check=check)


API_POLICY = """<policies>
  <inbound>
    <base />
    <authentication-managed-identity resource="https://cognitiveservices.azure.com" />
    <llm-emit-token-metric namespace="shopassist">
      <dimension name="agent" value="@(context.Product.Id)" />
    </llm-emit-token-metric>
  </inbound>
  <backend><base /></backend>
  <outbound><base /></outbound>
  <on-error><base /></on-error>
</policies>"""


def product_policy(tpm: int) -> str:
    """Quota par agent : une politique par produit (tokens-per-minute n'accepte pas d'expression)."""
    return f"""<policies>
  <inbound>
    <base />
    <llm-token-limit counter-key="@(context.Subscription.Id)" tokens-per-minute="{tpm}"
      estimate-prompt-tokens="true" remaining-tokens-header-name="x-remaining-tokens" />
  </inbound>
  <backend><base /></backend>
  <outbound><base /></outbound>
  <on-error><base /></on-error>
</policies>"""


def apim_up(_a) -> None:
    name = apim_name()
    svc = apim_get()
    if svc:
        say(f"= API Management {name} : déjà en place")
    else:
        say(f"API Management {name}, niveau Basic v2 (≈ {APIM_EUR_H:.2f} €/h, facturé à l'heure) : création…")
        apim_rest("put", "", {"location": LOCATION, "sku": {"name": APIM_SKU, "capacity": 1}, "tags": TAGS,
                              "identity": {"type": "SystemAssigned"},
                              "properties": {"publisherName": "ShopAssist",
                                             "publisherEmail": "formation@shopassist.local"}})
    t0 = time.time()
    while ((svc := apim_get()) or {}).get("properties", {}).get("provisioningState") != "Succeeded":
        state = (svc or {}).get("properties", {}).get("provisioningState")
        if state in ("Failed", "Canceled") or time.time() - t0 > 3600:
            raise SystemExit(f"API Management : état {state}")
        time.sleep(30)
    if time.time() - t0 > 60:
        say(f"+ API Management prêt en {int((time.time() - t0) / 60)} min")
    manual6.ensure_principal_role("APIM", svc["identity"]["principalId"], "Cognitive Services OpenAI User",
                                  account_id(), f"ressource {ACCOUNT}")
    apim_rest("put", "/apis/foundry", {"properties": {
        "displayName": "Modèles Foundry (passerelle IA)", "path": "foundry", "protocols": ["https"],
        "serviceUrl": f"https://{ACCOUNT}.openai.azure.com/openai", "subscriptionRequired": True,
        "subscriptionKeyParameterNames": {"header": "api-key", "query": "subscription-key"}}})
    apim_rest("put", "/apis/foundry/operations/chat", {"properties": {
        "displayName": "Chat completions", "method": "POST",
        "urlTemplate": "/deployments/{deployment}/chat/completions",
        "templateParameters": [{"name": "deployment", "type": "string", "required": True}]}})
    apim_rest("put", "/apis/foundry/policies/policy", {"properties": {"format": "rawxml", "value": API_POLICY}})
    say("+ API foundry : identité managée vers les modèles (aucune clé), métrique de jetons par agent")
    for agent, tpm in AGENT_PRODUCTS.items():
        apim_rest("put", f"/products/agent-{agent}", {"properties": {
            "displayName": f"Agent {agent}", "subscriptionRequired": True, "approvalRequired": False,
            "state": "published"}})
        apim_rest("put", f"/products/agent-{agent}/apis/foundry")
        apim_rest("put", f"/products/agent-{agent}/policies/policy",
                  {"properties": {"format": "rawxml", "value": product_policy(tpm)}})
        apim_rest("put", f"/subscriptions/agent-{agent}", {"properties": {
            "displayName": f"Agent {agent}", "scope": f"/products/agent-{agent}", "state": "active"}})
        say(f"+ produit et abonnement agent-{agent} : llm-token-limit {tpm} jetons/min")
    say(f"Coût : {APIM_EUR_H:.2f} €/h tant que l'instance existe. Après le tournage : make azure-apim-down")


def apim_key(agent: str) -> str:
    return apim_rest("post", f"/subscriptions/agent-{agent}/listSecrets")["primaryKey"]


def gateway_call(http: httpx.Client, base: str, key: str, text: str, max_tokens: int) -> httpx.Response:
    return http.post(f"{base}/foundry/deployments/chat-small-eu/chat/completions",
                     params={"api-version": "2024-10-21"}, headers={"api-key": key},
                     json={"messages": [{"role": "user", "content": text}], "max_completion_tokens": max_tokens})


def gateway_base() -> str:
    svc = apim_get()
    if not svc or svc.get("properties", {}).get("provisioningState") != "Succeeded":
        raise SystemExit("API Management absent ou en cours de création : make azure-apim-up")
    return svc["properties"]["gatewayUrl"]


def gateway_ask(a) -> None:
    base, key = gateway_base(), apim_key(a.agent)
    say(f"POST {apim_name()}.azure-api.net/foundry/…/chat-small-eu (abonnement agent-{a.agent})")
    with httpx.Client(timeout=120) as http:
        t0 = time.time()
        r = gateway_call(http, base, key, a.q, 300)
    if r.status_code != 200:
        say(f"→ HTTP {r.status_code} : {mask(r.text[:150])}")
        return
    out = r.json()
    usage = out.get("usage", {})
    for line in manual6.wrap(out["choices"][0]["message"]["content"].strip(), 96)[:6]:
        say(f"  {line}")
    say(f"→ HTTP 200 en {time.time() - t0:.1f} s · {usage.get('prompt_tokens')} + {usage.get('completion_tokens')} "
        f"jetons · quota restant : {r.headers.get('x-remaining-tokens', '?')} jetons/min")


def gateway_flood(a) -> None:
    base, key = gateway_base(), apim_key(a.agent)
    say(f"Rafale sur l'abonnement agent-{a.agent} (quota {AGENT_PRODUCTS.get(a.agent, '?')} jetons/min) :")
    with httpx.Client(timeout=120) as http:
        for i in range(1, a.count + 1):
            r = gateway_call(http, base, key, "Résume en trois phrases la politique de retour d'une boutique en ligne.",
                             300)
            if r.status_code == 429:
                say(f"  {i:>2}  HTTP 429  quota dépassé, réessayer dans {r.headers.get('retry-after', '?')} s")
                say("La passerelle refuse l'appel sans le transmettre au modèle : aucun jeton consommé.")
                return
            used = r.json().get("usage", {}).get("total_tokens") if r.status_code == 200 else None
            say(f"  {i:>2}  HTTP {r.status_code}  {used or '?'} jetons · restant {r.headers.get('x-remaining-tokens', '?')}")
    say("Quota non atteint : relancer, ou augmenter COUNT.")


def apim_hours() -> float | None:
    svc = apim_get()
    if not svc:
        return None
    # createdAtUtc = création du service ; systemData.createdAt garde la date de la première ressource du même nom
    created = svc["properties"].get("createdAtUtc") or (svc.get("systemData") or {}).get("createdAt")
    start = datetime.fromisoformat(created.replace("Z", "+00:00")) if created else datetime.now(timezone.utc)
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - start).total_seconds() / 3600


def apim_cost(_a) -> None:
    hours = apim_hours()
    if hours is None:
        say("Aucune instance API Management en place : coût courant 0 €.")
        return
    billed = max(1, int(-(-hours // 1)))
    say(f"API Management {apim_name()} (Basic v2) : en place depuis {int(hours)} h {int(hours % 1 * 60):02d} min")
    say(f"Coût au tarif public : {billed} h × {APIM_EUR_H:.4f} € ≈ {billed * APIM_EUR_H:.2f} € "
        "(appels de la démo compris dans le million inclus)")
    say(f"Pour comparer, un mois entier : Basic v2 ≈ {APIM_EUR_H * 730:.0f} €, Developer ≈ {0.0591 * 730:.0f} €")


def apim_down(_a) -> None:
    name = apim_name()
    svc = apim_get()
    if svc:
        apim_cost(_a)
        apim_rest("delete", "")
        principal = (svc.get("identity") or {}).get("principalId")
        if principal:
            subprocess.run(["az", "role", "assignment", "delete", "--assignee", principal, "--scope", account_id()],
                           capture_output=True)
        say(f"- API Management {name} supprimé")
    sub = az("account", "show", "--query", "id")
    purge = (f"https://management.azure.com/subscriptions/{sub}/providers/Microsoft.ApiManagement/locations/"
             f"{LOCATION}/deletedservices/{name}?api-version=2024-05-01")
    purged = subprocess.run(["az", "rest", "--method", "delete", "--url", purge], capture_output=True).returncode == 0
    if svc or purged:
        say("  instance purgée (nom réutilisable) ; facturation arrêtée")
    else:
        say("Aucune instance API Management : rien à supprimer.")


# --- 7.3 Key Vault et Private Endpoint ------------------------------------------------------------------
VNET, SUBNET, PE, DNS_ZONE = "vnet-shopassist-dev", "snet-private-endpoints", "pe-kv-shopassist", \
    "privatelink.vaultcore.azure.net"


def kv_name() -> str:
    return f"kv-shopassist-{sub_hash(8)}"


def env_value(key: str) -> str:
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip().strip('"')
    raise SystemExit(f"{key} absent de .env")


def kv_up(_a) -> None:
    name = kv_name()
    kv = az("keyvault", "show", "-n", name, "-g", RG, "--query", "id", check=False)
    if kv:
        say(f"= Key Vault {name} : déjà en place")
    else:
        kv = az("keyvault", "create", "-n", name, "-g", RG, "-l", LOCATION, "--sku", "standard",
                "--enable-rbac-authorization", "true", "--retention-days", "7", "--tags",
                *[f"{k}={v}" for k, v in TAGS.items()], "--query", "id")
        say(f"+ Key Vault {name} (Standard, autorisation RBAC, suppression réversible 7 jours)")
    manual6.ensure_role("Key Vault Secrets Officer", kv)
    secret = env_value("CARRIER_API_KEY")
    for attempt in range(12):
        res = subprocess.run(["az", "keyvault", "secret", "set", "--vault-name", name, "-n", "carrier-api-key",
                              "--file", "/dev/stdin", "-o", "none"], input=secret, capture_output=True, text=True)
        if res.returncode == 0:
            break
        if "Forbidden" not in res.stderr or attempt == 11:
            raise SystemExit("Key Vault : " + mask(manual6.az_error(res.stderr)))
        if attempt == 0:
            say("  droits en cours de propagation…")
        time.sleep(15)
    say(f"+ secret carrier-api-key enregistré ({len(secret)} caractères, valeur jamais affichée)")
    api = az("containerapp", "show", "-n", "shopassist-api", "-g", RG, "--query", "identity.principalId", check=False)
    if api:
        manual6.ensure_principal_role("shopassist-api", api, "Key Vault Secrets User", kv, f"Key Vault {name}")


def pe_ip() -> str | None:
    """Adresse privée du Private Endpoint, lue sur sa carte réseau (customDnsConfigs est vide avec une zone DNS privée)."""
    nic = az("network", "private-endpoint", "show", "-n", PE, "-g", RG, "--query", "networkInterfaces[0].id", check=False)
    if not nic:
        return None
    return az("network", "nic", "show", "--ids", nic, "--query", "ipConfigurations[0].privateIPAddress", check=False)


def pe_up(_a) -> None:
    name = kv_name()
    kv = az("keyvault", "show", "-n", name, "-g", RG, "--query", "id", check=False)
    if not kv:
        raise SystemExit("Key Vault absent : make azure-kv-up")
    if not az("network", "vnet", "show", "-n", VNET, "-g", RG, "--query", "id", check=False):
        az("network", "vnet", "create", "-n", VNET, "-g", RG, "-l", LOCATION, "--address-prefixes", "10.20.0.0/16",
           "--subnet-name", SUBNET, "--subnet-prefixes", "10.20.1.0/24", "--tags", *[f"{k}={v}" for k, v in TAGS.items()])
        say(f"+ VNet {VNET} (10.20.0.0/16), sous-réseau {SUBNET}")
    if not az("network", "private-dns", "zone", "show", "-n", DNS_ZONE, "-g", RG, "--query", "id", check=False):
        az("network", "private-dns", "zone", "create", "-n", DNS_ZONE, "-g", RG, "--tags",
           *[f"{k}={v}" for k, v in TAGS.items()])
        az("network", "private-dns", "link", "vnet", "create", "-n", "link-shopassist", "-g", RG, "-z", DNS_ZONE,
           "-v", VNET, "-e", "false")
        say(f"+ zone DNS privée {DNS_ZONE}, reliée au VNet")
    if not az("network", "private-endpoint", "show", "-n", PE, "-g", RG, "--query", "id", check=False):
        az("network", "private-endpoint", "create", "-n", PE, "-g", RG, "-l", LOCATION, "--vnet-name", VNET,
           "--subnet", SUBNET, "--private-connection-resource-id", kv, "--group-id", "vault",
           "--connection-name", "kv", "--tags", *[f"{k}={v}" for k, v in TAGS.items()])
        az("network", "private-endpoint", "dns-zone-group", "create", "-g", RG, "--endpoint-name", PE, "-n", "default",
           "--private-dns-zone", DNS_ZONE, "--zone-name", "vault")
    ip = pe_ip()
    say(f"+ Private Endpoint {PE} → {name} : adresse privée {ip or '?'} (≈ {PE_EUR_H} €/h)")
    az("keyvault", "update", "-n", name, "-g", RG, "--public-network-access", "Disabled")
    say("+ accès public du Key Vault coupé : il ne répond plus qu'aux adresses du VNet")


def pe_check(_a) -> None:
    import socket
    name = kv_name()
    host = f"{name}.vault.azure.net"
    try:
        _, aliases, addrs = socket.gethostbyname_ex(host)
        via = " → privatelink.vaultcore…" if any("privatelink" in x for x in aliases) else ""
        say(f"DNS depuis le poste : {name}.vault.azure.net{via} → {addrs[0]} (adresse publique)")
    except OSError:
        say("DNS depuis le poste : pas de résolution")
    ip = pe_ip()
    say(f"DNS dans le VNet (zone {DNS_ZONE}) : {name} → {ip or '?'} (adresse privée)")
    res = subprocess.run(["az", "keyvault", "secret", "show", "--vault-name", name, "-n", "carrier-api-key",
                          "--query", "name", "-o", "tsv"], capture_output=True, text=True)
    if res.returncode == 0:
        say("Lecture du secret depuis le poste : autorisée (accès public encore ouvert ?)")
    else:
        err = manual6.az_error(res.stderr)
        why = "accès public désactivé" if "ublic network access" in err or "Forbidden" in err else mask(err)[:80]
        say(f"Lecture du secret depuis le poste : refusée ({why})")


def pe_down(_a) -> None:
    name = kv_name()
    for args, label in ((["network", "private-endpoint", "delete", "-n", PE, "-g", RG], f"Private Endpoint {PE}"),
                        (["network", "private-dns", "link", "vnet", "delete", "-n", "link-shopassist", "-g", RG,
                          "-z", DNS_ZONE, "--yes"], "lien DNS"),
                        (["network", "private-dns", "zone", "delete", "-n", DNS_ZONE, "-g", RG, "--yes"],
                         f"zone {DNS_ZONE}"),
                        (["network", "vnet", "delete", "-n", VNET, "-g", RG], f"VNet {VNET}"),
                        (["keyvault", "delete", "-n", name, "-g", RG], f"Key Vault {name}")):
        res = subprocess.run(["az", *args, "-o", "none"], capture_output=True, text=True)
        say(f"- {label}" if res.returncode == 0 else f"= {label} : absent")
    if subprocess.run(["az", "keyvault", "purge", "-n", name, "-l", LOCATION, "-o", "none"],
                      capture_output=True).returncode == 0:
        say("  Key Vault purgé (nom réutilisable)")


def azd_set(key: str, value: str) -> None:
    subprocess.run(["azd", "env", "set", key, value], cwd=ROOT, capture_output=True, check=True)


# --- 7.6 et 7.7 : Terraform, sorties filmables --------------------------------------------------------------
TF_DIR = ROOT / "infra" / "envs" / "azure"
TF_PLAN = "azure.tfplan"


def terraform(*args: str, stream=None) -> int:
    env = {**os.environ, "TF_IN_AUTOMATION": "1"}
    try:
        env["TF_VAR_carrier_api_key"] = env.get("TF_VAR_carrier_api_key") or env_value("CARRIER_API_KEY")
    except SystemExit:
        pass
    proc = subprocess.Popen(["terraform", f"-chdir={TF_DIR}", args[0], "-no-color", "-input=false", *args[1:]], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    errors = []
    for line in proc.stdout:
        if line.startswith("Error:") or line.startswith("│ Error:"):
            errors.append(line.replace("│", "").strip())
        if stream:
            stream(line.rstrip("\n"))
    code = proc.wait()
    if code:
        raise SystemExit(mask(errors[0] if errors else f"terraform {args[0]} : code {code}")[:250])
    return code


def tf_init() -> None:
    if not (TF_DIR / ".terraform" / "terraform.tfstate").exists():
        terraform("init", "-reconfigure", "-backend-config=../../backend-azure.hcl")


def short_address(addr: str) -> str:
    """module.foundry.azurerm_cognitive_deployment.chat_main -> foundry › cognitive_deployment.chat_main"""
    parts = addr.split(".")
    mods = [parts[i + 1].split("[")[0] for i, x in enumerate(parts) if x == "module"]
    tail = ".".join(parts[-2:]).replace("azurerm_", "").replace("azapi_resource", "azapi")
    return " › ".join(mods + [tail])


def tf_plan(_a) -> None:
    import collections
    tf_init()
    terraform("plan", f"-out={TF_PLAN}")
    res = subprocess.run(["terraform", f"-chdir={TF_DIR}", "show", "-json", TF_PLAN], capture_output=True, text=True)
    changes = [r for r in json.loads(res.stdout).get("resource_changes", []) if r["mode"] == "managed"]
    count = collections.Counter()
    for r in changes:
        for act in r["change"]["actions"]:
            count[act] += 1
    by_type = collections.Counter(r["type"] for r in changes if "create" in r["change"]["actions"])
    say("Ressources à créer, par type :")
    for t, n in sorted(by_type.items(), key=lambda x: (-x[1], x[0])):
        say(f"  {n:>2}  {t}")
    say(f"Plan : {count['create']} à créer, {count['update']} à modifier, {count['delete']} à détruire "
        f"(enregistré dans infra/envs/azure/{TF_PLAN})")


def tf_apply(_a) -> None:
    import re
    if not (TF_DIR / TF_PLAN).exists():
        raise SystemExit("Aucun plan enregistré : make azure-tf-plan")
    t0 = time.time()
    done = re.compile(r"^(\S+): Creation complete after (\S+)")

    def show(line: str) -> None:
        if m := done.match(line):
            say(f"  + {short_address(m.group(1)):<62} {m.group(2)}")
        elif line.startswith("Apply complete!"):
            say(line)
    terraform("apply", TF_PLAN, stream=show)
    (TF_DIR / TF_PLAN).unlink(missing_ok=True)
    say(f"Durée totale : {int((time.time() - t0) // 60)} min {int((time.time() - t0) % 60):02d} s")


def tf_destroy(a) -> None:
    import re
    if a.confirm != "oui":
        raise SystemExit("terraform destroy de infra/envs/azure : relancer avec CONFIRM=oui")
    tf_init()
    t0 = time.time()
    done = re.compile(r"^(\S+): Destruction complete after (\S+)")
    n = 0

    def show(line: str) -> None:
        nonlocal n
        if m := done.match(line):
            n += 1
            if n <= 20:
                say(f"  - {short_address(m.group(1)):<62} {m.group(2)}")
        elif line.startswith("Destroy complete!"):
            say(line)
    terraform("destroy", "-auto-approve", stream=show)
    say(f"Durée totale : {int((time.time() - t0) // 60)} min {int((time.time() - t0) % 60):02d} s")


# --- 7.6 et 7.7 : destruction de la version manuelle, ou nettoyage après terraform destroy ----------------
def destroy_manual(a) -> None:
    if a.confirm != "oui":
        raise SystemExit("Destruction de rg-shopassist-dev et rg-shopassist-dev-foundry : relancer avec CONFIRM=oui")
    t0 = time.time()
    groups = [rg for rg in (RG, AZD_RG) if az("group", "exists", "-n", rg)]
    for rg in groups:
        subprocess.run(["az", "group", "delete", "-n", rg, "--yes", "--no-wait"], capture_output=True)
        say(f"- groupe {rg} : suppression lancée")
    while any(az("group", "exists", "-n", rg) for rg in groups):
        time.sleep(20)
    if groups:
        say(f"  groupes supprimés en {int((time.time() - t0) / 60)} min")
    # Noms globaux réservés après suppression : purge (ressource Foundry, Key Vault, API Management)
    if subprocess.run(["az", "cognitiveservices", "account", "purge", "-l", LOCATION, "-g", RG, "-n", ACCOUNT],
                      capture_output=True).returncode == 0:
        say(f"- ressource Foundry {ACCOUNT} purgée (nom réutilisable)")
    if subprocess.run(["az", "keyvault", "purge", "-n", kv_name(), "-l", LOCATION], capture_output=True).returncode == 0:
        say(f"- Key Vault {kv_name()} purgé")
    sub = az("account", "show", "--query", "id")
    purge = (f"https://management.azure.com/subscriptions/{sub}/providers/Microsoft.ApiManagement/locations/"
             f"{LOCATION}/deletedservices/{apim_name()}?api-version=2024-05-01")
    if subprocess.run(["az", "rest", "--method", "delete", "--url", purge], capture_output=True).returncode == 0:
        say(f"- API Management {apim_name()} purgé")
    # Environnement azd : le registre a disparu avec rg-shopassist-dev-foundry -> azd up en recréera un
    for key, value in {"AZD_FOUNDRY_ACR_MODE": "create", "AZURE_CONTAINER_REGISTRY_RESOURCE_ID": "",
                       "AZURE_CONTAINER_REGISTRY_ENDPOINT": "", "AZD_FOUNDRY_MONITORING_MODE": "none",
                       "APPLICATIONINSIGHTS_CONNECTION_STRING": ""}.items():
        azd_set(key, value)
    say("Environnement azd remis à zéro (registre recréé au prochain azd up). Inscription Entra du MCP conservée.")


# --- 7.4 Traces ---------------------------------------------------------------------------------------
def tracing(_a) -> None:
    appi = az("monitor", "app-insights", "component", "show", "-a", "appi-shopassist-dev", "-g", RG,
              "--query", "{id:id,cs:connectionString}", check=False)
    if not appi:
        raise SystemExit("Application Insights absent : make azure-monitoring")
    conn = f"{account_id()}/projects/{PROJECT}/connections/appi-shopassist-dev"
    url = f"https://management.azure.com{conn}?api-version=2025-06-01"
    if az("rest", "--method", "get", "--url", url, "--query", "name", check=False):
        say("= Application Insights appi-shopassist-dev : déjà relié au projet")
    else:
        body = {"properties": {"category": "AppInsights", "target": appi["id"], "authType": "ApiKey",
                               "isSharedToAll": True, "credentials": {"key": appi["cs"]},
                               "metadata": {"ApiType": "Azure", "ResourceId": appi["id"]}}}
        az("rest", "--method", "put", "--url", url, "--body", json.dumps(body),
           "--headers", "Content-Type=application/json")
        say(f"+ connexion AppInsights du projet {PROJECT} → appi-shopassist-dev (onglet Traces, playground)")
    azd_set("APPLICATIONINSIGHTS_CONNECTION_STRING", appi["cs"])
    azd_set("AZD_FOUNDRY_MONITORING_MODE", "none")      # connexion faite ici (ou par Terraform) : azd n'y touche plus
    say("Orchestrateur : traces LangGraph (gen_ai.*) vers Application Insights au prochain make azure-agents-deploy")


# --- 7.5 Évaluations ------------------------------------------------------------------------------------
EVALUATORS = [("task_completion", "tâche accomplie"), ("task_adherence", "consignes respectées")]


def project_openai(method: str, path: str, body: dict | None = None) -> dict:
    r = httpx.request(method, f"{manual6.project_endpoint()}/openai/v1{path}", json=body, timeout=120,
                      headers={"Authorization": f"Bearer {ai_token()}"})
    if r.status_code >= 400:
        try:
            err = r.json().get("error") or {}
            detail = err.get("message") if isinstance(err, dict) else str(err)
        except ValueError:
            detail = r.text[:200]
        raise SystemExit(f"Foundry Evaluations {r.status_code} : {mask(str(detail))[:200]}")
    return r.json() if r.content else {}


def collect(n: int) -> list[dict]:
    from agentcore_ask import ask_orchestrator, plain
    rows = [json.loads(l) for l in (ROOT / "evals" / "datasets" / "golden.jsonl").read_text().splitlines() if l.strip()]
    url = f"{manual6.project_endpoint()}/agents/orchestrator/endpoint/protocols/invocations?api-version=v1"
    items = []
    with httpx.Client(timeout=300, headers={"Authorization": f"Bearer {ai_token()}"}) as http:
        for i, row in enumerate(rows[:n], 1):
            try:
                answer, _line, _ = ask_orchestrator(http, url, row["customer_id"], row["input"], f"eval-{int(time.time())}-{i}")
            except httpx.HTTPError as exc:
                answer = f"(erreur {type(exc).__name__})"
            items.append({"item": {"query": row["input"], "response": plain(answer).strip(),
                                   "expected": (row.get("expected_contains") or [""])[0]}})
            total = min(n, len(rows))
            if i == 1 or i % 5 == 0 or i == total:
                print(f"  réponses de l'orchestrateur : {i}/{total}", flush=True)
    return items


# Juge des évaluateurs Foundry : chat-main-eu (gpt-5.5) échoue en erreur 500 (21/11/2026)
JUDGE = "chat-small-eu"


def evaluate(a) -> None:
    say(f"Jeu de référence : {a.n} questions de evals/datasets/golden.jsonl, posées à l'orchestrateur Foundry")
    items = collect(a.n)
    criteria = [{"type": "azure_ai_evaluator", "name": n, "evaluator_name": f"builtin.{n}",
                 "initialization_parameters": {"deployment_name": JUDGE},
                 "data_mapping": {"query": "{{item.query}}", "response": "{{item.response}}"}} for n, _ in EVALUATORS]
    criteria.append({"type": "string_check", "name": "contient_attendu", "input": "{{item.response}}",
                     "reference": "{{item.expected}}", "operation": "ilike"})
    ev = project_openai("post", "/evals", {
        "name": f"shopassist-golden-{datetime.now():%Y%m%d-%H%M}",
        "data_source_config": {"type": "custom", "include_sample_schema": False, "item_schema": {
            "type": "object", "properties": {k: {"type": "string"} for k in ("query", "response", "expected")},
            "required": ["query", "response"]}},
        "testing_criteria": criteria})
    run = project_openai("post", f"/evals/{ev['id']}/runs", {
        "name": "orchestrateur", "data_source": {"type": "jsonl", "source": {"type": "file_content", "content": items}}})
    say(f"Évaluation {ev['name']} lancée (juge : {JUDGE}) ; résultats dans le portail, onglet Evaluation")
    t0 = time.time()
    while run.get("status") in ("queued", "in_progress", "running"):
        if time.time() - t0 > 900:
            raise SystemExit("Évaluation encore en cours après 15 min : voir le portail")
        time.sleep(10)
        run = project_openai("get", f"/evals/{ev['id']}/runs/{run['id']}")
    if run.get("status") != "completed":
        raise SystemExit(f"Évaluation : {run.get('status')}, {mask(str((run.get('error') or {}).get('message', ''))).splitlines()[0][:110] if (run.get('error') or {}).get('message') else 'cause inconnue'}")
    labels = dict(EVALUATORS) | {"contient_attendu": "réponse attendue présente"}
    rows = []
    for res in run.get("per_testing_criteria_results") or []:
        name = res.get("testing_criteria", "")
        key = next((k for k in labels if name.startswith(k)), name)
        total = (res.get("passed") or 0) + (res.get("failed") or 0)
        rows.append([labels.get(key, key), f"{res.get('passed', 0)}/{total}",
                     f"{100 * (res.get('passed') or 0) / total:.0f} %" if total else "—"])
    for line in table(rows, ["Critère", "Réussis", "Taux"]):
        say(line)
    counts = run.get("result_counts") or {}
    say(f"Lignes : {counts.get('passed', '?')} réussies, {counts.get('failed', '?')} en échec, "
        f"{counts.get('errored', 0)} en erreur · {int(time.time() - t0)} s")
    (ROOT / "evals" / "reports").mkdir(exist_ok=True)
    (ROOT / "evals" / "reports" / "foundry-eval-azure.json").write_text(
        json.dumps({"eval": ev["name"], "results": rows, "counts": counts}, ensure_ascii=False, indent=2))


# --- 7.7 Étiquettes et coûts --------------------------------------------------------------------------
def tags(_a) -> None:
    sub = az("account", "show", "--query", "id")
    n = 0
    for rg in (RG, AZD_RG):
        if not az("group", "exists", "-n", rg):
            continue
        az("group", "update", "-n", rg, "--tags", *[f"{k}={v}" for k, v in TAGS.items()], "ManagedBy=manual")
        for rid in az("resource", "list", "-g", rg, "--query", "[].id") or []:
            res = subprocess.run(["az", "tag", "update", "--resource-id", rid, "--operation", "Merge", "--tags",
                                  *[f"{k}={v}" for k, v in TAGS.items()], "-o", "none"], capture_output=True, text=True)
            n += res.returncode == 0
    say(f"+ Project=shopassist, Environment=dev sur 2 groupes de ressources et {n} ressources")
    url = (f"https://management.azure.com/subscriptions/{sub}/providers/Microsoft.CostManagement/settings/"
           "taginheritance?api-version=2024-08-01")
    ok = az("rest", "--method", "put", "--url", url, "--headers", "Content-Type=application/json", "--body",
            json.dumps({"kind": "taginheritance", "properties": {"preferContainerTags": False}}), check=False)
    say("+ héritage des étiquettes activé dans Cost Management (groupes → ressources, mois en cours)" if ok is not None
        else "  héritage des étiquettes : à activer dans Cost Management > Settings (droits insuffisants ?)")
    untagged = [r for rg in (RG, AZD_RG) if az("group", "exists", "-n", rg)
                for r in az("resource", "list", "-g", rg, "--query", "[?tags.Project!='shopassist'].name") or []]
    say(f"Ressources sans l'étiquette : {len(untagged)}" + (f" ({', '.join(untagged[:4])})" if untagged else ""))


def costs(_a) -> None:
    sub = az("account", "show", "--query", "id")
    url = (f"https://management.azure.com/subscriptions/{sub}/providers/Microsoft.CostManagement/query"
           "?api-version=2025-03-01")

    def query(filt: dict | None) -> list:
        body = {"type": "ActualCost", "timeframe": "MonthToDate", "dataset": {
            "granularity": "None", "aggregation": {"cost": {"name": "Cost", "function": "Sum"}},
            "grouping": [{"type": "Dimension", "name": "ServiceName"}], **({"filter": filt} if filt else {})}}
        for attempt in range(3):     # Cost Management limite le débit des requêtes (429)
            res = subprocess.run(["az", "rest", "--method", "post", "--url", url, "--headers",
                                  "Content-Type=application/json", "--body", json.dumps(body), "-o", "json"],
                                 capture_output=True, text=True)
            if res.returncode == 0:
                return json.loads(res.stdout)["properties"]["rows"]
            if "429" not in res.stderr and "Too many" not in res.stderr:
                raise SystemExit("Cost Management : " + mask(manual6.az_error(res.stderr)))
            time.sleep(20)
        raise SystemExit("Cost Management : trop de requêtes, réessayer dans une minute")

    tagged = query({"tags": {"name": "Project", "operator": "In", "values": ["shopassist"]}})
    everything = query(None)
    cur = {"EUR": "€"}.get((tagged or everything or [[0, "", "EUR"]])[0][-1], "€")
    rows = [[r[1] or "(autre)", f"{r[0]:.2f} {cur}"] for r in sorted(tagged, key=lambda r: -r[0]) if r[0] >= 0.005]
    say("Coûts du mois en cours, étiquette Project=shopassist (données en retard de 8 à 24 h) :")
    for line in table(rows[:12] or [["(aucun coût étiqueté pour l'instant)", ""]], ["Service", "Coût"]):
        say(line)
    total_t, total_all = sum(r[0] for r in tagged), sum(r[0] for r in everything)
    say(f"Total étiqueté : {total_t:.2f} {cur} · abonnement entier : {total_all:.2f} {cur} "
        f"· non étiqueté : {total_all - total_t:.2f} {cur}")
    for b in az("consumption", "budget", "list", "--query", "[].{n:name,a:amount,s:currentSpend.amount}",
                check=False) or []:
        say(f"Budget {b['n']} : {float(b['s'] or 0):.2f} / {float(b['a']):.0f} {cur} "
            f"({100 * float(b['s'] or 0) / float(b['a']):.0f} %)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in {"rbac": rbac, "rbac-check": rbac_check, "apim-up": apim_up, "apim-cost": apim_cost,
                     "apim-down": apim_down, "kv-up": kv_up, "pe-up": pe_up, "pe-check": pe_check,
                     "pe-down": pe_down, "tracing": tracing, "tags": tags, "costs": costs}.items():
        sub.add_parser(name).set_defaults(fn=fn)
    p = sub.add_parser("gateway-ask")
    p.add_argument("--agent", default="orders")
    p.add_argument("q", nargs="?", default="Bonjour ! Donne-moi un conseil d'emballage pour un colis fragile.")
    p.set_defaults(fn=gateway_ask)
    p = sub.add_parser("gateway-flood")
    p.add_argument("--agent", default="analyst")
    p.add_argument("--count", type=int, default=15)
    p.set_defaults(fn=gateway_flood)
    for name, fn in {"tf-plan": tf_plan, "tf-apply": tf_apply}.items():
        sub.add_parser(name).set_defaults(fn=fn)
    p = sub.add_parser("tf-destroy")
    p.add_argument("--confirm", default="")
    p.set_defaults(fn=tf_destroy)
    p = sub.add_parser("destroy-manual")
    p.add_argument("--confirm", default="")
    p.set_defaults(fn=destroy_manual)
    p = sub.add_parser("eval")
    p.add_argument("--n", type=int, default=10)
    p.set_defaults(fn=evaluate)
    a = ap.parse_args()
    try:
        a.fn(a)
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
