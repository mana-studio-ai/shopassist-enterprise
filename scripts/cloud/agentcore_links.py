"""Vérifie les liaisons entre les runtimes AgentCore déployés (module 4.5) : make aws-link-runtimes.

Les runtimes se désignent par leur nom (`agentcore://orders`, cf. agentcore/agentcore.json et config/agents.aws.yaml)
et se trouvent eux-mêmes au premier appel : aucun second déploiement n'est nécessaire. Ce script fait, avec la session
du poste, ce que font les runtimes : il résout chaque nom, lit l'état du runtime, puis appelle son point d'entrée en
SigV4 (Agent Card pour les agents A2A, initialize pour le serveur MCP). Les numéros de compte sont masqués à l'écran.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "core" / "domain"))
from shopassist_domain import agentcore  # noqa: E402

MASK = re.compile(r"\d{12}")


def masked(text: str) -> str:
    return MASK.sub("…", text)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--region", default=os.getenv("AWS_REGION", "eu-central-1"))
    ap.add_argument("--target", default=os.getenv("AGENTCORE_TARGET", "default"))
    args = ap.parse_args()
    os.environ["AWS_REGION"], os.environ["AGENTCORE_TARGET"] = args.region, args.target
    import boto3
    control = boto3.client("bedrock-agentcore-control", region_name=args.region)
    project = json.loads((ROOT / "agentcore" / "agentcore.json").read_text())
    catalog = yaml.safe_load((ROOT / "config" / "agents.aws.yaml").read_text())["agents"]
    SigV4 = agentcore.sigv4_auth(httpx.Auth)
    failures = 0
    print(f"Runtimes du projet (cible {args.target}, région {args.region})")
    for rt in project["runtimes"]:
        name, protocol = rt["name"], rt.get("protocol", "HTTP")
        try:
            arn = agentcore._resolve_arn(name)
            status = control.get_agent_runtime(agentRuntimeId=arn.rsplit("/", 1)[-1])["status"]
            url = agentcore.runtime_url(arn, mcp=protocol == "MCP")
            headers = {agentcore.SESSION_HEADER: agentcore.session_id(), **agentcore.identity_headers("C001")}
            with httpx.Client(timeout=60, auth=SigV4(), headers=headers) as http:
                if protocol == "A2A":
                    r = http.get(url + ".well-known/agent-card.json")
                    check = f"Agent Card « {r.json().get('name')} »" if r.status_code == 200 else f"HTTP {r.status_code}"
                elif protocol == "MCP":
                    r = http.post(url, headers={"Accept": "application/json, text/event-stream"},
                                  json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                                      "protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "aws-link-runtimes", "version": "1"}}})
                    check = "initialize MCP OK" if r.status_code == 200 else f"HTTP {r.status_code}"
                else:
                    check = "invoqué par l'API (make aws-invoke-raw)"
                    r = None
            ok = status == "READY" and (r is None or r.status_code == 200)
        except Exception as exc:  # runtime absent, droits, réseau
            ok, status, check = False, "—", masked(str(exc))[:120]
        failures += not ok
        print(f"  {'OK ' if ok else 'KO '} {name:<13} {protocol:<4} {status:<8} {check}")
    print("\nLiaisons déclarées")
    for rt in project["runtimes"]:
        for e in rt.get("envVars", []):
            if e["value"].startswith(agentcore.SCHEME):
                print(f"  {rt['name']} → {e['name']}={e['value']}")
    for name, entry in catalog.items():
        print(f"  orchestrator → {name} : {entry['url']} ({entry.get('auth', 'aucune')})")
    print("\nToutes les liaisons répondent." if not failures else f"\n{failures} runtime(s) en échec.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
