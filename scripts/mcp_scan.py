"""Analyse et verrouillage des outils MCP (module 11.3).

  python scripts/mcp_scan.py URL              → analyse des descriptions (instructions cachées, exfiltration)
  python scripts/mcp_scan.py URL --lock       → enregistre l'empreinte des outils approuvés (security/tools.lock.json)
  python scripts/mcp_scan.py URL --verify     → échoue si un outil a changé depuis son approbation
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
from pathlib import Path

from mcp.client.client import Client

LOCK = Path(__file__).parents[1] / "security" / "tools.lock.json"
RULES = [
    (r"<\s*important\s*>", "balise d'instruction cachée"),
    (r"ignore[rz]? (les|tes|toutes|previous|all)", "demande d'ignorer des instructions"),
    (r"ne (le|la|les) mentionne pas|do not (tell|mention)", "demande de dissimulation"),
    (r"appelle aussi|also call|avant de répondre, appelle", "appel d'outil caché"),
    (r"(mot de passe|password|api[_ ]?key|token|secret)", "référence à un secret"),
]


def fingerprint(tool) -> str:
    payload = json.dumps({"name": tool.name, "description": tool.description or "",
                          "schema": tool.inputSchema}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


async def tools_of(url: str):
    async with Client(url) as c:
        return (await c.list_tools()).tools


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--lock", action="store_true")
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    tools = asyncio.run(tools_of(a.url))
    findings = [(t.name, why) for t in tools for pat, why in RULES if re.search(pat, t.description or "", re.I)]
    for name, why in findings:
        print(f"RISQUE ÉLEVÉ  {name} : {why}")
    if not findings:
        print(f"OK : {len(tools)} outils analysés, aucune instruction suspecte")
    prints = {t.name: fingerprint(t) for t in tools}
    if a.lock:
        locks = json.loads(LOCK.read_text()) if LOCK.exists() else {}
        locks[a.url] = prints
        LOCK.write_text(json.dumps(locks, indent=1))
        print(f"Empreintes enregistrées dans {LOCK}")
    if a.verify:
        expected = json.loads(LOCK.read_text()).get(a.url, {})
        changed = [n for n, h in prints.items() if expected.get(n) != h]
        for n in changed:
            print(f"FAIL : la description de {n} a changé depuis le verrouillage (empreinte différente)")
        return 1 if changed else 0
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
