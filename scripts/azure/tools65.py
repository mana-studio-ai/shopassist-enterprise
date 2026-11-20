"""Vidéo 6.5 (toolbox) : serveur MCP Commandes sur Container Apps, toolbox du projet, Application Insights.

    make azure-mcp-deploy     # image, environnement Container Apps, application (ingress externe, Entra obligatoire)
    make azure-toolbox        # connexions MCP et AI Search, toolbox shopassist-tools (azd ai connection / toolbox)
    make azure-monitoring     # Log Analytics + Application Insights, reliés au projet au prochain azd up

Sécurité : le serveur MCP n'accepte que des jetons Entra émis pour son inscription d'application, et seulement
l'identité managée du projet Foundry (celle qu'utilise la toolbox). Aucun secret. Sorties courtes, sans GUID complet,
identifiant d'abonnement ni URL de portail.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from manual6 import ACCOUNT, PROJECT, RG, az, mask, say, search_name, KB_INDEX  # noqa: E402

ROOT = Path(__file__).parents[2]
LOCATION = os.getenv("AZURE_LOCATION", "swedencentral")
ENV_NAME = "cae-shopassist-dev"
MCP_APP = "orders-mcp"
MCP_IMAGE = "shopassist-orders-mcp"
APP_REG = "shopassist-orders-mcp"
TOOLBOX = "shopassist-tools"
MCP_CONNECTION = "orders-mcp"
SEARCH_CONNECTION = "shopassist-search"
LOG_WORKSPACE = "log-shopassist-dev"
APP_INSIGHTS = "appi-shopassist-dev"


def azd(*args: str, check: bool = True) -> str:
    res = subprocess.run(["azd", *args, "--no-prompt"], cwd=ROOT, capture_output=True, text=True)
    out = "\n".join(l for l in (res.stdout + res.stderr).splitlines()
                    if "Update available" not in l and "aka.ms/azd/upgrade" not in l)
    if res.returncode and check:
        raise SystemExit(mask(out.strip().splitlines()[-1] if out.strip() else "erreur azd"))
    return out


def azd_env(key: str) -> str:
    res = subprocess.run(["azd", "env", "get-value", key], cwd=ROOT, capture_output=True, text=True)
    return res.stdout.strip() if res.returncode == 0 else ""


def registry() -> tuple[str, str]:
    """Registre créé par azd (6.4) : nom et serveur de connexion."""
    rid = azd_env("AZURE_CONTAINER_REGISTRY_RESOURCE_ID")
    if not rid:
        raise SystemExit("Registre introuvable : lancer d'abord make azure-agents-up (6.4).")
    name = rid.rstrip("/").split("/")[-1]
    return name, azd_env("AZURE_CONTAINER_REGISTRY_ENDPOINT") or f"{name}.azurecr.io"


def project_principal() -> str:
    """Identité managée du projet Foundry (celle de la toolbox et de ses connexions)."""
    pid = az("cognitiveservices", "account", "show", "-n", ACCOUNT, "-g", RG, "--query", "id") + f"/projects/{PROJECT}"
    return az("resource", "show", "--ids", pid, "--query", "identity.principalId")


BASE_REPO, BASE_TAG = "base/python", "3.12-slim"


def base_image(acr: str, server: str) -> str:
    """Image de base python:3.12-slim copiée une fois dans le registre (az acr import) : les builds ACR Tasks ne
    tirent plus d'ECR Public, dont la limite de débit (toomanyrequests) peut tomber pendant un tournage."""
    tags = az("acr", "repository", "show-tags", "-n", acr, "--repository", BASE_REPO, check=False) or []
    if BASE_TAG not in tags:
        az("acr", "import", "-n", acr, "--source", f"public.ecr.aws/docker/library/python:{BASE_TAG}",
           "--image", f"{BASE_REPO}:{BASE_TAG}")
        say(f"+ Image de base python:{BASE_TAG} importée dans le registre")
    return f"{server}/{BASE_REPO}:{BASE_TAG}"


def acr_build(acr: str, server: str, image: str, dockerfile: str) -> None:
    res = subprocess.run(["az", "acr", "build", "-r", acr, "-t", image, "-f", dockerfile, "--build-arg",
                          f"BASE_IMAGE={base_image(acr, server)}", ".", "--no-logs", "-o", "none"],
                         cwd=ROOT, capture_output=True, text=True)
    if res.returncode:
        raise SystemExit(mask((res.stderr.strip().splitlines() or ["échec de la construction"])[-1]))


def image_tag() -> str:
    res = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    return res.stdout.strip() or "dev"


def ensure_env() -> None:
    """Environnement Container Apps partagé (MCP en 6.5, API en 6.7), en consommation : 0 € à zéro réplique."""
    if az("containerapp", "env", "show", "-n", ENV_NAME, "-g", RG, check=False):
        say(f"= Environnement Container Apps {ENV_NAME} (consommation) : déjà en place")
    else:
        az("containerapp", "env", "create", "-n", ENV_NAME, "-g", RG, "-l", LOCATION, "--logs-destination", "none")
        say(f"+ Environnement Container Apps {ENV_NAME} (consommation, 0 € à zéro réplique)")


# --- Inscription d'application Entra (audience du serveur MCP) --------------------------------------------------
def app_registration() -> tuple[str, str]:
    """(appId, URI d'identifiant) de l'inscription shopassist-orders-mcp, créée au besoin (jetons v2)."""
    found = az("ad", "app", "list", "--display-name", APP_REG, "--query", "[0].appId")
    if found:
        say(f"= Inscription d'application {APP_REG} : déjà en place")
        app_id = found
    else:
        app_id = az("ad", "app", "create", "--display-name", APP_REG, "--sign-in-audience", "AzureADMyOrg",
                    "--query", "appId")
        say(f"+ Inscription d'application {APP_REG} (audience du serveur MCP, aucun secret)")
    uri = f"api://{app_id}"
    # Jetons v2 (émetteur …/v2.0, audience = appId) et URI d'identifiant, en un seul PATCH Microsoft Graph :
    # « az ad app update --set api.requestedAccessTokenVersion=2 » échoue quand l'objet api est encore vide.
    object_id = az("ad", "app", "show", "--id", app_id, "--query", "id")
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump({"identifierUris": [uri], "api": {"requestedAccessTokenVersion": 2}}, f)
    try:
        az("rest", "--method", "patch", "--uri", f"https://graph.microsoft.com/v1.0/applications/{object_id}",
           "--headers", "Content-Type=application/json", "--body", f"@{f.name}")
    finally:
        os.unlink(f.name)
    if not az("ad", "sp", "list", "--filter", f"appId eq '{app_id}'", "--query", "[0].id"):
        az("ad", "sp", "create", "--id", app_id)
    return app_id, uri


def restrict_auth(app_id: str, uri: str, allowed: list[str]) -> None:
    """Authentification intégrée obligatoire (401 sans jeton), audience de l'inscription, appelants autorisés."""
    tenant = az("account", "show", "--query", "tenantId")
    app_rid = az("containerapp", "show", "-n", MCP_APP, "-g", RG, "--query", "id")
    body = {"properties": {
        "platform": {"enabled": True},
        "globalValidation": {"unauthenticatedClientAction": "Return401"},
        "identityProviders": {"azureActiveDirectory": {
            "enabled": True,
            "registration": {"clientId": app_id, "openIdIssuer": f"https://login.microsoftonline.com/{tenant}/v2.0"},
            "validation": {"allowedAudiences": [app_id, uri],
                           "defaultAuthorizationPolicy": {"allowedPrincipals": {"identities": allowed}}}}}}}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(body, f)
    try:
        az("rest", "--method", "put", "--uri", f"https://management.azure.com{app_rid}/authConfigs/current"
           "?api-version=2025-01-01", "--body", f"@{f.name}")
    finally:
        os.unlink(f.name)
    say(f"  authentification Entra obligatoire : 401 sans jeton, {len(allowed)} identité autorisée (projet Foundry)")


# --- 6.5 : serveur MCP sur Container Apps -------------------------------------------------------------------
def mcp_deploy(_a) -> None:
    acr, server = registry()
    tag = image_tag()
    say(f"Image {MCP_IMAGE}:{tag} construite dans le registre (ACR Tasks)…")
    acr_build(acr, server, f"{MCP_IMAGE}:{tag}", "mcp-servers/orders/Dockerfile")
    say(f"+ Image {MCP_IMAGE}:{tag}")

    ensure_env()

    env_vars = ["STRICT_IDENTITY=true", "TRUST_AUTHENTICATED_CALLER=true", "MCP_ALLOWED_HOSTS=*"]
    if az("containerapp", "show", "-n", MCP_APP, "-g", RG, check=False):
        az("containerapp", "update", "-n", MCP_APP, "-g", RG, "--image", f"{server}/{MCP_IMAGE}:{tag}",
           "--set-env-vars", *env_vars)
        say(f"= Application {MCP_APP} : nouvelle révision ({tag})")
    else:
        az("containerapp", "create", "-n", MCP_APP, "-g", RG, "--environment", ENV_NAME,
           "--image", f"{server}/{MCP_IMAGE}:{tag}", "--registry-server", server, "--registry-identity", "system",
           "--system-assigned", "--ingress", "external", "--target-port", "8100", "--transport", "http",
           "--min-replicas", "0", "--max-replicas", "1", "--cpu", "0.25", "--memory", "0.5Gi",
           "--env-vars", *env_vars)
        say(f"+ Application {MCP_APP} : ingress externe HTTPS, 0 à 1 réplique, identité managée (AcrPull)")
    app_id, uri = app_registration()
    restrict_auth(app_id, uri, [project_principal()])
    fqdn = az("containerapp", "show", "-n", MCP_APP, "-g", RG, "--query", "properties.configuration.ingress.fqdn")
    say(f"Point d'accès MCP : https://{fqdn.split('.')[0]}.…/mcp")


def mcp_check(_a) -> None:
    """Vérification filmable : sans jeton → 401 ; santé du conteneur (sonde interne) inchangée."""
    import httpx
    fqdn = az("containerapp", "show", "-n", MCP_APP, "-g", RG, "--query", "properties.configuration.ingress.fqdn")
    try:   # 0 réplique : le premier appel réveille l'application (20 à 60 s)
        r = httpx.post(f"https://{fqdn}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                       headers={"Accept": "application/json, text/event-stream"}, timeout=180)
    except httpx.HTTPError as exc:
        raise SystemExit(f"Appel anonyme de {MCP_APP} : pas de réponse ({type(exc).__name__}), relancer dans 1 min")
    verdict = "refusé, jeton Entra exigé" if r.status_code == 401 else "inattendu : authentification non active ?"
    say(f"Appel anonyme de {MCP_APP} → HTTP {r.status_code} ({verdict})")


# --- 6.5 : toolbox --------------------------------------------------------------------------------------------
def toolbox(_a) -> None:
    fqdn = az("containerapp", "show", "-n", MCP_APP, "-g", RG, "--query", "properties.configuration.ingress.fqdn",
              check=False)
    if not fqdn:
        raise SystemExit("Serveur MCP absent : lancer d'abord make azure-mcp-deploy.")
    app_id = az("ad", "app", "list", "--display-name", APP_REG, "--query", "[0].appId")
    search = az("search", "service", "show", "-n", search_name(), "-g", RG, "--query", "id")
    # L'identité du projet lit l'index (connexion AI Search sans clé)
    principal = project_principal()
    if not az("role", "assignment", "list", "--assignee", principal, "--role", "Search Index Data Reader",
              "--scope", search, "--query", "[0].id"):
        az("role", "assignment", "create", "--assignee-object-id", principal, "--assignee-principal-type",
           "ServicePrincipal", "--role", "Search Index Data Reader", "--scope", search)
    azd("ai", "connection", "create", MCP_CONNECTION, "--kind", "remote-tool", "--target", f"https://{fqdn}/mcp",
        "--auth-type", "project-managed-identity", "--audience", f"api://{app_id}", "--force")
    say(f"+ Connexion {MCP_CONNECTION} : MCP distant, identité managée du projet (audience de l'inscription)")
    azd("ai", "connection", "create", SEARCH_CONNECTION, "--kind", "cognitive-search", "--target",
        f"https://{search_name()}.search.windows.net/", "--auth-type", "project-managed-identity", "--force")
    say(f"+ Connexion {SEARCH_CONNECTION} : AI Search (index {KB_INDEX}), identité managée du projet")
    spec = {"name": TOOLBOX, "description": "Outils ShopAssist : commandes (MCP) et documentation (Foundry IQ)",
            "connections": [{"name": MCP_CONNECTION}, {"name": SEARCH_CONNECTION, "index": KB_INDEX}]}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(spec, f, ensure_ascii=False)
    try:
        exists = TOOLBOX in azd("ai", "toolbox", "list", check=False)
        if exists:
            azd("ai", "toolbox", "delete", TOOLBOX, "--force", check=False)
        azd("ai", "toolbox", "create", TOOLBOX, "--from-file", f.name)
    finally:
        os.unlink(f.name)
    say(f"+ Toolbox {TOOLBOX} : 2 connexions (MCP Commandes, Foundry IQ)")
    say("  point d'accès MCP de la toolbox écrit dans l'environnement azd (TOOLBOX_SHOPASSIST_TOOLS_MCP_ENDPOINT)")
    say("Suite : make azure-agents-deploy (les agents Commandes et Remboursement passent par la toolbox)")


# --- Traces : Application Insights relié au projet ------------------------------------------------------------
def monitoring(_a) -> None:
    ws = az("monitor", "log-analytics", "workspace", "show", "-n", LOG_WORKSPACE, "-g", RG, "--query", "id",
            check=False)
    if ws:
        say(f"= Espace Log Analytics {LOG_WORKSPACE} : déjà en place")
    else:
        ws = az("monitor", "log-analytics", "workspace", "create", "-n", LOG_WORKSPACE, "-g", RG, "-l", LOCATION,
                "--retention-time", "30", "--query", "id")
        say(f"+ Espace Log Analytics {LOG_WORKSPACE} (30 jours, au volume ingéré)")
    appi = az("monitor", "app-insights", "component", "show", "-a", APP_INSIGHTS, "-g", RG, "--query", "id",
              check=False)
    if appi:
        say(f"= Application Insights {APP_INSIGHTS} : déjà en place")
    else:
        appi = az("monitor", "app-insights", "component", "create", "-a", APP_INSIGHTS, "-g", RG, "-l", LOCATION,
                  "--workspace", ws, "--kind", "web", "--application-type", "web", "--query", "id")
        say(f"+ Application Insights {APP_INSIGHTS} (sur {LOG_WORKSPACE})")
    azd("env", "set", "AZD_FOUNDRY_MONITORING_MODE", "reuse-connect")
    azd("env", "set", "AZURE_APPLICATION_INSIGHTS_RESOURCE_ID", appi)
    say("Connexion au projet Foundry : au prochain make azure-agents-up (mode reuse-connect)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in {"mcp-deploy": mcp_deploy, "mcp-check": mcp_check, "toolbox": toolbox,
                     "monitoring": monitoring}.items():
        sub.add_parser(name).set_defaults(fn=fn)
    a = ap.parse_args()
    a.fn(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
