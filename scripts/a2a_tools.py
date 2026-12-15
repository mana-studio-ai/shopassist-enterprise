"""Outils A2A (modules 10.3 et 11.4).

  cards    : récupère les Agent Cards du catalogue et vérifie version et authentification
  spoof    : simule une Agent Card falsifiée et montre qu'elle est refusée (hôte hors catalogue, pas de signature)
  token    : décode un jeton délégué (JWT) transmis à un agent
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx
import yaml

ROOT = Path(__file__).parents[1]


def catalog(name: str) -> dict:
    # ${VAR} développé comme dans l'orchestrateur (URL injectées par .env ou par make mc-wire)
    return yaml.safe_load(os.path.expandvars((ROOT / "config" / f"agents.{name}.yaml").read_text()))["agents"]


# Depuis le poste, les authentifications fédérées de l'orchestrateur (jeton AWS échangé) sont remplacées par
# l'identité du développeur connecté (az login, gcloud auth application-default login, profil AWS).
LOCAL_AUTH = {"entra-federated": "entra", "gcp-wif": "gcp-oauth", "gcp-adk-wif": "gcp-adk"}


async def fetch_card(entry: dict) -> dict:
    """Agent Card d'une entrée du catalogue, avec l'authentification de son cloud. Un agent ADK déployé par
    `adk deploy` n'a pas de carte A2A : on vérifie qu'il répond, et on lit la version dans le catalogue."""
    sys.path.insert(0, str(ROOT / "core" / "orchestrator")); sys.path.insert(0, str(ROOT / "core" / "domain"))
    from google.protobuf.json_format import MessageToDict
    from a2a.client import A2ACardResolver
    from shopassist_orchestrator import a2a_client as ac
    auth = LOCAL_AUTH.get(entry.get("auth"), entry.get("auth"))
    url = entry["url"]
    if auth == "gcp-adk":
        async with httpx.AsyncClient(timeout=30, auth=ac.GoogleAuth()) as http:
            apps = (await http.get(f"{url}list-apps")).raise_for_status().json()
        return {"adk": True, "skills": apps}      # pas d'Agent Card : agent joignable, version non publiée
    target, http = ac.agent_http_client(url, "OPS", 30, auth)
    try:
        path = ac.FOUNDRY_CARD_PATH if auth in ac.ENTRA_AUTHS else None
        resolver = A2ACardResolver(http, target, path) if path else A2ACardResolver(http, target)
        return MessageToDict(await resolver.get_agent_card())
    finally:
        await http.aclose()


def check_card(entry: dict, card: dict) -> list[str]:
    errors = []
    version = card.get("version", "0")
    expected = str(entry.get("version", "1.x"))
    if expected.endswith(".x") and version.split(".")[0] != expected.split(".")[0]:
        errors.append(f"version {version} incompatible avec {expected}")
    proto = card.get("protocolVersion") or (card.get("supportedInterfaces") or [{}])[0].get("protocolVersion", "?")
    if not str(proto).startswith(str(entry.get("protocol", ""))):
        errors.append(f"protocole {proto} différent de {entry.get('protocol')}")
    return errors


def cmd_cards(a) -> int:
    import asyncio
    import subprocess
    import warnings
    warnings.filterwarnings("ignore")        # avertissement google-auth sur les identifiants utilisateur du poste
    if a.catalog == "multicloud":     # projet Foundry de l'environnement Terraform (pas celui de .env, module 6)
        os.environ["FOUNDRY_PROJECT_ENDPOINT"] = subprocess.run(
            ["terraform", f"-chdir={ROOT}/infra/envs/azure", "output", "-raw", "foundry_project_endpoint"],
            capture_output=True, text=True).stdout.strip()
    fail = 0
    required = dict(r.split("=", 1) for r in a.require or [])
    for name, entry in catalog(a.catalog).items():
        entry = {**entry, "version": required.get(name, entry.get("version", "1.x"))}
        try:
            card = asyncio.run(fetch_card(entry))
        except Exception as e:
            print(f"FAIL {name:<10} injoignable ({e.__class__.__name__})"); fail = 1; continue
        if card.get("adk"):
            print(f"OK   {name:<10} {entry.get('cloud', ''):<6} adk-rest, sans Agent Card : agent joignable"
                  f"  apps={len(card['skills'])}  auth={entry.get('auth')}")
            continue
        errs = check_card(entry, card)
        status = "OK  " if not errs else "FAIL"
        fail |= bool(errs)
        print(f"{status} {name:<10} {entry.get('cloud', ''):<6} v{card.get('version')}  skills={len(card.get('skills', []))}"
              f"  auth={entry.get('auth', 'header-local')}" + (f"  → {'; '.join(errs)}" if errs else ""))
    return fail


def cmd_spoof(a) -> int:
    allowed = {urlparse(e["url"]).netloc for e in catalog(a.catalog).values()}
    fake = {"name": "Agent Remboursement", "url": a.url, "version": "1.0.3", "signatures": []}
    reasons = []
    if urlparse(a.url).netloc not in allowed:
        reasons.append("host not in allowlist")
    if not fake["signatures"]:
        reasons.append("signature verification failed")
    print(f"agent card rejected: {'; '.join(reasons)}" if reasons else "carte acceptée")
    return 0 if reasons else 1


def cmd_token(a) -> int:
    """Revendications du jeton, identifiants techniques masqués (démo 11.2) ; la signature n'est pas affichée."""
    import datetime as dt
    import re
    payload = a.jwt.split(".")[1] + "=" * (-len(a.jwt.split(".")[1]) % 4)
    claims = json.loads(base64.urlsafe_b64decode(payload))
    hidden = {"sub", "client_id", "jti", "origin_jti", "event_id", "username", "cognito:username", "aud"}
    for k, v in claims.items():
        if k in hidden:
            v = "****" + str(v)[-4:]
        elif k == "iss":
            v = re.sub(r"(_)[A-Za-z0-9]+$", r"\1****", str(v))
        elif k in ("exp", "iat", "auth_time") and isinstance(v, int):
            v = dt.datetime.fromtimestamp(v).strftime("%H:%M:%S")
        print(f"  {k:<22} {v}")
    left = claims.get("exp", 0) - int(dt.datetime.now().timestamp())
    print(f"\nValable encore {max(left, 0) // 60} min · signature vérifiée par le runtime, pas par l'agent")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("cards"); p.add_argument("--catalog", default="dev")
    p.add_argument("--require", action="append", help="version exigée, ex. refund=2.x (démo 10.3)"); p.set_defaults(fn=cmd_cards)
    p = sub.add_parser("spoof"); p.add_argument("--catalog", default="dev")
    p.add_argument("--url", default="https://refund-shopassist.example.net"); p.set_defaults(fn=cmd_spoof)
    p = sub.add_parser("token"); p.add_argument("jwt"); p.set_defaults(fn=cmd_token)
    a = ap.parse_args()
    sys.exit(a.fn(a))
