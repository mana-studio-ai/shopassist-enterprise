"""Défi final (module 18) : la politique Cedar de l'agent Fidélité, testée directement sur la passerelle.

Chaque appel part avec le jeton Cognito de Sarah (client C001), comme le ferait l'agent : la décision revient à la
passerelle, pas au code de l'agent. Aucun identifiant de compte ni jeton n'est affiché.
    make aws-loyalty-policy-test
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx2
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client

sys.path.insert(0, str(Path(__file__).parent))
from cognito_users import access_token  # noqa: E402

from shopassist_domain import agentcore  # noqa: E402

GATEWAY = os.getenv("LOYALTY_GATEWAY", f"agentcore-gateway://shopassist-{os.getenv('AGENTCORE_TARGET', 'dev')}-gateway")
CASES = [
    ("Sarah : son solde de points", "get_points", {"customer_id": "C001"}),
    ("Sarah : le solde de Karim", "get_points", {"customer_id": "C002"}),
    ("Sarah : geste de 15 €", "grant_gesture", {"customer_id": "C001", "amount": 15}),
    ("Sarah : geste de 20 €", "grant_gesture", {"customer_id": "C001", "amount": 20}),
    ("Sarah : geste de 50 €", "grant_gesture", {"customer_id": "C001", "amount": 50}),
    ("Sarah : geste de 10 € pour Karim", "grant_gesture", {"customer_id": "C002", "amount": 10}),
]
DENIED = ("AuthorizeActionException", "Tool Execution Denied", "policy enforcement", "not authorized")


def _text(exc: BaseException) -> str:
    return " | ".join([str(exc)] + [_text(e) for e in getattr(exc, "exceptions", ())])


async def call(url: str, token: str, tool: str, args: dict) -> tuple[str, str]:
    # Comme l'agent : le jeton de Sarah, et son identité dans l'en-tête que la passerelle relaie au serveur d'outils
    headers = {"Authorization": f"Bearer {token}", **agentcore.identity_headers("C001")}
    http = httpx2.AsyncClient(headers=headers, timeout=30)
    try:
        async with Client(streamable_http_client(url, http_client=http)) as c:
            res = await c.call_tool(f"loyalty-tools___{tool}", args)
        text = " ".join(getattr(p, "text", "") for p in res.content)
    except Exception as exc:          # la passerelle répond par une erreur JSON-RPC quand la politique refuse
        text = _text(exc)
    if any(m in text for m in DENIED):
        return "REFUSÉ", "politique Cedar de la passerelle"
    try:
        out = json.loads(text)
    except ValueError:
        return "ERREUR", text[:60]
    if "points" in out:
        return "AUTORISÉ", f"{out['points']} points"
    return ("AUTORISÉ", f"{out.get('amount')} € accordés") if out.get("status") == "granted" else \
        ("REFUSÉ", f"serveur d'outils : {out.get('reason') or out.get('error')}")


async def main() -> int:
    url = agentcore.resolve_gateway(GATEWAY)
    token = access_token("sarah")
    print(f"Passerelle {GATEWAY.split('://')[1]}, cible loyalty-tools, jeton de Sarah (client C001)\n")
    print(f"{'Appel':<34} {'Décision':<10} Détail")
    print(f"{'-' * 34} {'-' * 10} {'-' * 34}")
    for label, tool, args in CASES:
        decision, detail = await call(url, token, tool, args)
        print(f"{label:<34} {decision:<10} {detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
