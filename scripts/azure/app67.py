"""Vidéos 6.7 et 6.8 : API sur Container Apps, Console sur le site statique d'un compte de stockage.

    make azure-push-api     # image de l'API construite dans le registre (ACR Tasks)
    make azure-api          # Container App shopassist-api : identité managée, Foundry Agent Consumer, 0 réplique au repos
    make azure-api-health   # GET /health (adresse abrégée à l'écran)
    make azure-console      # build de la Console, site statique du stockage (swedencentral), CORS restreint
    make azure-scenarios    # make scenarios BACKEND=azure contre l'API déployée

Aucun secret écrit ni affiché, aucune clé de compte : rôles Entra de la session az.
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
from tools65 import ENV_NAME, LOCATION, acr_build, ensure_env, image_tag, registry  # noqa: E402

ROOT = Path(__file__).parents[2]
API_APP = "shopassist-api"
API_IMAGE = "shopassist-api"
# 6.8 : Static Web Apps ne propose que West Europe dans l'UE, et cette région refuse les nouveaux clients
# (RequestDisallowedByAzure, 20/11/2026). La Console est servie par le site statique d'un compte de stockage
# en swedencentral (HTTPS, $web), publié avec l'identité Entra du poste (aucune clé de compte).


def short(fqdn: str) -> str:
    return fqdn.split(".")[0] + ".…"


def api_fqdn(check: bool = True) -> str | None:
    fqdn = az("containerapp", "show", "-n", API_APP, "-g", RG, "--query", "properties.configuration.ingress.fqdn",
              check=False)
    if not fqdn and check:
        raise SystemExit("API absente : lancer d'abord make azure-api.")
    return fqdn


def push_api(_a) -> None:
    acr, server = registry()
    tag = image_tag()
    say(f"Image {API_IMAGE}:{tag} construite dans le registre (ACR Tasks)…")
    acr_build(acr, server, f"{API_IMAGE}:{tag}", "api/Dockerfile")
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
    import time

    import httpx
    fqdn = api_fqdn()
    started, warned, r = time.monotonic(), False, None
    while time.monotonic() - started < 240:       # 0 réplique : démarrage à froid de 30 s à 2 min
        try:
            r = httpx.get(f"https://{fqdn}/health", timeout=30)
            if r.status_code == 200:
                break
        except httpx.HTTPError:
            r = None
        if not warned:
            say("démarrage à froid de l'API (0 réplique au repos)…")
            warned = True
        time.sleep(5)
    if r is None or r.status_code != 200:
        raise SystemExit(f"GET https://{short(fqdn)}/health : pas de réponse en 4 min "
                         f"({r.status_code if r is not None else 'délai dépassé'})")
    say(f"GET https://{short(fqdn)}/health → {r.status_code} {json.dumps(r.json(), ensure_ascii=False)} "
        f"({time.monotonic() - started:.0f} s)")


def storage_name() -> str:
    """Nom du compte de stockage de la Console, unique par abonnement (le nom est global)."""
    import hashlib
    return "stshopassist" + hashlib.sha1(az("account", "show", "--query", "id").encode()).hexdigest()[:8]


def console(_a) -> None:
    import time
    fqdn = api_fqdn()
    say("Console : build de production (Vite)…")
    res = subprocess.run(["make", "-s", "console-build", f"API_URL=https://{fqdn}", "BACKEND=azure"], cwd=ROOT,
                         capture_output=True, text=True)
    if res.returncode:
        raise SystemExit(mask((res.stderr.strip().splitlines() or ["échec du build"])[-1]))
    name = storage_name()
    acct = az("storage", "account", "show", "-n", name, "-g", RG, "--query", "id", check=False)
    if acct:
        say(f"= Compte de stockage {name} : déjà en place")
    else:
        acct = az("storage", "account", "create", "-n", name, "-g", RG, "-l", LOCATION, "--sku", "Standard_LRS",
                  "--kind", "StorageV2", "--min-tls-version", "TLS1_2", "--allow-blob-public-access", "false",
                  "--https-only", "true", "--query", "id")
        say(f"+ Compte de stockage {name} (swedencentral, LRS, HTTPS seulement)")
    manual6.ensure_role("Storage Blob Data Contributor", acct)      # publication avec la session az (sans clé)
    az("storage", "blob", "service-properties", "update", "--account-name", name, "--auth-mode", "login",
       "--static-website", "--index-document", "index.html", "--404-document", "index.html")
    files = sum(1 for f in (ROOT / "console" / "dist").rglob("*") if f.is_file())
    for attempt in range(12):          # le rôle met jusqu'à quelques minutes à s'appliquer
        res = subprocess.run(["az", "storage", "blob", "upload-batch", "--account-name", name, "--auth-mode", "login",
                              "-d", "$web", "-s", str(ROOT / "console" / "dist"), "--overwrite", "-o", "none"],
                             capture_output=True, text=True)
        if res.returncode == 0:
            break
        if "AuthorizationPermissionMismatch" not in res.stderr or attempt == 11:
            raise SystemExit("Publication de la Console : " + mask(manual6.az_error(res.stderr)))
        if attempt == 0:
            say("  droits en cours de propagation…")
        time.sleep(15)
    web = az("storage", "account", "show", "-n", name, "-g", RG, "--query", "primaryEndpoints.web").rstrip("/")
    host = web.split("//", 1)[1]
    say(f"+ Console publiée ({files} fichiers) : https://{short(host)}")
    az("containerapp", "update", "-n", API_APP, "-g", RG, "--set-env-vars", f"CORS_ORIGINS={web}")
    say("  CORS de l'API limité à l'origine de la Console")


def scenarios(a) -> int:
    fqdn = api_fqdn()
    return subprocess.run(["make", "-s", "scenarios", "BACKEND=azure"], cwd=ROOT,
                          env={**os.environ, "API_URL": f"https://{fqdn}"}).returncode


def public_ip() -> str:
    import httpx
    return httpx.get("https://api.ipify.org", timeout=20).text.strip()


def api_lock(_a) -> None:
    """Restriction d'accès : seule l'adresse IP publique du poste joint l'API (navigateur et scénarios)."""
    ip = public_ip()
    api_fqdn()
    az("containerapp", "ingress", "access-restriction", "set", "-n", API_APP, "-g", RG, "--rule-name", "poste",
       "--ip-address", f"{ip}/32", "--action", "Allow", "--description", "Poste de tournage")
    say(f"API {API_APP} : accès limité à l'adresse IP publique du poste ; les autres reçoivent 403")
    say("Si l'adresse du poste change : relancer make azure-api-lock")


def api_unlock(_a) -> None:
    az("containerapp", "ingress", "access-restriction", "remove", "-n", API_APP, "-g", RG, "--rule-name", "poste",
       check=False)
    say(f"API {API_APP} : restriction d'accès retirée (publique)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in {"push-api": push_api, "api": api, "api-health": api_health, "console": console,
                     "scenarios": scenarios, "api-lock": api_lock, "api-unlock": api_unlock}.items():
        sub.add_parser(name).set_defaults(fn=fn)
    a = ap.parse_args()
    return a.fn(a) or 0


if __name__ == "__main__":
    sys.exit(main())
