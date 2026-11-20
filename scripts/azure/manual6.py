"""Version manuelle Azure du module 6 (méthode hybride) : une sous-commande par étape filmée, appelée par `make azure-*`.

Règles : sortie courte et en français (ni JSON brut, ni jeton, ni identifiant d'abonnement, ni GUID complet, ni chemin
personnel), commandes non interactives et relançables. Authentification : `az login` (aucune clé).

    python3 scripts/azure/manual6.py deployments
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

RG = os.getenv("AZURE_RG", "rg-shopassist-dev")
ACCOUNT = os.getenv("AZURE_AI_ACCOUNT", "shopassist-dev-resource")
ARM_API = "2026-09-01"   # Microsoft.CognitiveServices, version stable (relevée le 20/11/2026)

# Modèles du cours (versions.md) : un principal, un petit, un modèle d'embedding (mémoire, vidéo 6.6).
# Capacité en milliers de jetons par minute (quota Data Zone Standard de swedencentral au 20/11/2026 : 333 / 200 / 1000).
MODELS = {
    "chat-main-eu": {"name": "gpt-5.5", "version": "2026-04-24", "capacity": 100},
    "chat-small-eu": {"name": "gpt-5.4-mini", "version": "2026-03-17", "capacity": 100},
    "embed-eu": {"name": "text-embedding-3-small", "version": "1", "capacity": 100},
}
SKU = "DataZoneStandard"
SKU_LABELS = {"DataZoneStandard": "Data Zone UE", "GlobalStandard": "Global", "Standard": "Régional",
              "DataZoneProvisionedManaged": "Data Zone PTU", "GlobalProvisionedManaged": "Global PTU"}

_GUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_SUB_PATH = re.compile(r"/subscriptions/[^/\s\"']+", re.I)


# --- Affichage ---------------------------------------------------------------------------------------
def mask(text: str) -> str:
    """Retire identifiants d'abonnement, GUID et e-mails d'une ligne affichée."""
    text = _SUB_PATH.sub("/subscriptions/…", text)
    text = _GUID.sub(lambda m: m.group()[:4] + "…", text)
    return _EMAIL.sub("…@…", text)


def say(text: str = "") -> None:
    print(mask(text), flush=True)


def table(rows: list[list[str]], headers: list[str]) -> list[str]:
    """Tableau texte aligné (largeur ≤ 100 colonnes pour asciinema)."""
    cells = [headers] + rows
    widths = [max(len(str(r[i])) for r in cells) for i in range(len(headers))]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    out = [fmt.format(*headers), fmt.format(*("─" * w for w in widths))]
    out += [fmt.format(*map(str, r)) for r in rows]
    return [line.rstrip() for line in out]


def deployment_rows(deployments: list[dict]) -> list[list[str]]:
    """Lignes lisibles à partir de la réponse ARM des déploiements."""
    rows = []
    for d in sorted(deployments, key=lambda d: d["name"]):
        props, sku = d.get("properties", {}), d.get("sku", {})
        model = props.get("model", {})
        rows.append([d["name"], f"{model.get('name', '?')} ({model.get('version', '?')})",
                     SKU_LABELS.get(sku.get("name", ""), sku.get("name", "?")), f"{sku.get('capacity', '?')} k",
                     props.get("raiPolicyName", "—"), "prêt" if props.get("provisioningState") == "Succeeded"
                     else props.get("provisioningState", "?").lower()])
    return rows


# --- Appels Azure (az CLI, session az login) ----------------------------------------------------------
def az(*args: str, check: bool = True) -> dict | list | None:
    res = subprocess.run(["az", *args, "-o", "json"], capture_output=True, text=True)
    if res.returncode:
        if not check:
            return None
        raise SystemExit(mask(res.stderr.strip().splitlines()[-1] if res.stderr.strip() else "erreur az"))
    return json.loads(res.stdout) if res.stdout.strip() else None


def account_url(path: str = "") -> str:
    sub = az("account", "show", "--query", "id")
    return (f"https://management.azure.com/subscriptions/{sub}/resourceGroups/{RG}/providers/"
            f"Microsoft.CognitiveServices/accounts/{ACCOUNT}{path}?api-version={ARM_API}")


def arm(method: str, path: str, body: dict | None = None, check: bool = True):
    args = ["rest", "--method", method, "--url", account_url(path)]
    if body is not None:
        args += ["--body", json.dumps(body), "--headers", "Content-Type=application/json"]
    return az(*args, check=check)


def list_deployments() -> list[dict]:
    return (arm("get", "/deployments") or {}).get("value", [])


# --- 6.1 Déploiements de modèles ---------------------------------------------------------------------
def deployments(_a) -> None:
    rows = deployment_rows(list_deployments())
    if not rows:
        say("Aucun déploiement dans la ressource Foundry.")
        return
    say(f"Ressource Foundry {ACCOUNT} ({RG})")
    for line in table(rows, ["Déploiement", "Modèle", "Type", "Débit", "Guardrail", "État"]):
        say(line)


def deploy_models(_a) -> None:
    current = {d["name"]: d for d in list_deployments()}
    for name, m in MODELS.items():
        d = current.get(name)
        model = (d or {}).get("properties", {}).get("model", {})
        if d and model.get("name") == m["name"] and model.get("version") == m["version"] \
                and d.get("sku", {}).get("name") == SKU:
            say(f"= {name:<14} {m['name']} ({m['version']}), Data Zone UE : déjà en place")
            continue
        if d and d.get("sku", {}).get("name") != SKU:   # le type d'un déploiement ne se change pas en place
            arm("delete", f"/deployments/{name}")
            say(f"- {name:<14} {SKU_LABELS.get(d['sku']['name'], d['sku']['name'])} supprimé")
            current.pop(name)
            d = None
        body = {"sku": {"name": SKU, "capacity": m["capacity"]},
                "properties": {"model": {"format": "OpenAI", "name": m["name"], "version": m["version"]},
                               "versionUpgradeOption": "OnceCurrentVersionExpired",
                               "raiPolicyName": (d or {}).get("properties", {}).get("raiPolicyName",
                                                                                     "Microsoft.DefaultV2")}}
        arm("put", f"/deployments/{name}", body)
        say(f"+ {name:<14} {m['name']} ({m['version']}), Data Zone UE, {m['capacity']} k jetons/min")
    # Les déploiements Global Standard du module 0 traitent les données hors de l'UE : remplacés ci-dessus.
    for name, d in current.items():
        if d.get("sku", {}).get("name") == "GlobalStandard":
            arm("delete", f"/deployments/{name}")
            say(f"- {name:<14} Global Standard supprimé (remplacé par Data Zone UE)")
    say("Déploiements prêts : make azure-deployments")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, fn in {"deployments": deployments, "deploy-models": deploy_models}.items():
        sub.add_parser(name).set_defaults(fn=fn)
    args = parser.parse_args()
    args.fn(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
