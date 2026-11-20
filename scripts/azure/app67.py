"""Vidéos 6.7 et 6.8 : API sur Container Apps, Console sur Static Web Apps.

    make azure-push-api     # image de l'API construite dans le registre (ACR Tasks)
    make azure-api          # Container App shopassist-api : identité managée, Foundry Agent Consumer, 0 réplique au repos
    make azure-api-health   # GET /health (adresse abrégée à l'écran)
    make azure-console      # build de la Console, Static Web App Free, publication, CORS de l'API restreint
    make azure-scenarios    # make scenarios BACKEND=azure contre l'API déployée

Aucun secret écrit ni affiché : le jeton de déploiement de la Static Web App est lu et passé à la CLI en mémoire.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import manual6  # noqa: E402
from manual6 import ACCOUNT, PROJECT, RG, az, mask, say  # noqa: E402
from tools65 import ENV_NAME, LOCATION, ensure_env, image_tag, registry  # noqa: E402

ROOT = Path(__file__).parents[2]
API_APP = "shopassist-api"
API_IMAGE = "shopassist-api"
SWA = "swa-shopassist-dev"
SWA_LOCATION = "westeurope"       # Static Web Apps : pas de swedencentral ; West Europe reste dans l'UE


def short(fqdn: str) -> str:
    return fqdn.split(".")[0] + ".…"


def api_fqdn(check: bool = True) -> str | None:
    fqdn = az("containerapp", "show", "-n", API_APP, "-g", RG, "--query", "properties.configuration.ingress.fqdn",
              check=False)
    if not fqdn and check:
        raise SystemExit("API absente : lancer d'abord make azure-api.")
    return fqdn


def push_api(_a) -> None:
    acr, _server = registry()
    tag = image_tag()
    say(f"Image {API_IMAGE}:{tag} construite dans le registre (ACR Tasks)…")
    res = subprocess.run(["az", "acr", "build", "-r", acr, "-t", f"{API_IMAGE}:{tag}", "-f", "api/Dockerfile", ".",
                          "--no-logs", "-o", "none"], cwd=ROOT, capture_output=True, text=True)
    if res.returncode:
        raise SystemExit(mask((res.stderr.strip().splitlines() or ["échec de la construction"])[-1]))
    say(f"+ Image {API_IMAGE}:{tag}")


def api(_a) -> None:
    _acr, server = registry()
    tag = image_tag()
    ensure_env()
    orch = f"{manual6.project_endpoint()}/agents/orchestrator/endpoint/protocols/invocations?api-version=v1"
    env_vars = ["CLOUD=azure", f"ORCHESTRATOR_URL={orch}", f"FOUNDRY_PROJECT_ENDPOINT={manual6.project_endpoint()}",
                "AGENTS_CATALOG=/src/config/agents.azure.yaml", "CORS_ORIGINS=http://localhost:3001"]
    if az("containerapp", "show", "-n", API_APP, "-g", RG, check=False):
        az("containerapp", "update", "-n", API_APP, "-g", RG, "--image", f"{server}/{API_IMAGE}:{tag}",
           "--set-env-vars", *env_vars)
        say(f"= Application {API_APP} : nouvelle révision ({tag})")
    else:
        az("containerapp", "create", "-n", API_APP, "-g", RG, "--environment", ENV_NAME,
           "--image", f"{server}/{API_IMAGE}:{tag}", "--registry-server", server, "--registry-identity", "system",
           "--system-assigned", "--ingress", "external", "--target-port", "8080", "--transport", "http",
           "--min-replicas", "0", "--max-replicas", "2", "--cpu", "0.5", "--memory", "1Gi", "--env-vars", *env_vars)
        say(f"+ Application {API_APP} : ingress HTTPS, 0 à 2 répliques, identité managée")
    principal = az("containerapp", "show", "-n", API_APP, "-g", RG, "--query", "identity.principalId")
    project = az("cognitiveservices", "account", "show", "-n", ACCOUNT, "-g", RG, "--query", "id") + f"/projects/{PROJECT}"
    manual6.ensure_principal_role(API_APP, principal, "Foundry Agent Consumer", project, f"projet {PROJECT}")
    say(f"Orchestrateur : hosted agent orchestrator (invocations, jeton Entra). Santé : make azure-api-health")


def api_health(_a) -> None:
    import httpx
    fqdn = api_fqdn()
    r = httpx.get(f"https://{fqdn}/health", timeout=120)      # premier appel : démarrage à froid (0 réplique)
    say(f"GET https://{short(fqdn)}/health → {r.status_code} {json.dumps(r.json(), ensure_ascii=False)}")


def console(_a) -> None:
    fqdn = api_fqdn()
    say("Console : build de production (Vite)…")
    res = subprocess.run(["make", "-s", "console-build", f"API_URL=https://{fqdn}", "BACKEND=azure"], cwd=ROOT,
                         capture_output=True, text=True)
    if res.returncode:
        raise SystemExit(mask((res.stderr.strip().splitlines() or ["échec du build"])[-1]))
    if az("staticwebapp", "show", "-n", SWA, "-g", RG, check=False):
        say(f"= Static Web App {SWA} (Free) : déjà en place")
    else:
        az("staticwebapp", "create", "-n", SWA, "-g", RG, "-l", SWA_LOCATION, "--sku", "Free")
        say(f"+ Static Web App {SWA} (Free, 0 €, {SWA_LOCATION})")
    token = az("staticwebapp", "secrets", "list", "-n", SWA, "-g", RG, "--query", "properties.apiKey")
    res = subprocess.run(["npx", "--yes", "@azure/static-web-apps-cli@2.0.10", "deploy", "console/dist",
                          "--env", "production"], cwd=ROOT, capture_output=True, text=True,
                         env={**os.environ, "SWA_CLI_DEPLOYMENT_TOKEN": token})
    if res.returncode:
        raise SystemExit(mask((res.stderr.strip().splitlines() or res.stdout.strip().splitlines() or ["échec"])[-1]))
    host = az("staticwebapp", "show", "-n", SWA, "-g", RG, "--query", "defaultHostname")
    say(f"+ Console publiée : https://{short(host)}")
    az("containerapp", "update", "-n", API_APP, "-g", RG, "--set-env-vars", f"CORS_ORIGINS=https://{host}")
    say(f"  CORS de l'API limité à l'origine de la Console")


def scenarios(a) -> int:
    fqdn = api_fqdn()
    return subprocess.run(["make", "-s", "scenarios", "BACKEND=azure"], cwd=ROOT,
                          env={**os.environ, "API_URL": f"https://{fqdn}"}).returncode


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in {"push-api": push_api, "api": api, "api-health": api_health, "console": console,
                     "scenarios": scenarios}.items():
        sub.add_parser(name).set_defaults(fn=fn)
    a = ap.parse_args()
    return a.fn(a) or 0


if __name__ == "__main__":
    sys.exit(main())
