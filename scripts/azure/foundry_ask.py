"""Question à l'orchestrateur hébergé sur Foundry, en sortie filmable (module 6.5) : make azure-ask Q="…".

Même présentation que make aws-ask : la réponse, puis une ligne de trace (« route gpt-5.4-mini → a2a orders ok →
tool get_order_status »), et la cause des étapes en échec. Jeton Entra de la session az (aucune clé). Pas d'URL, de
GUID ni d'identifiant de session à l'écran. AGENT=<spécialiste> : appel A2A direct (make azure-agent-ask).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "cloud"))
sys.path.insert(0, str(Path(__file__).parent))
import manual6  # noqa: E402
from agentcore_ask import ask_orchestrator, plain  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--agent", default="orchestrator")
    ap.add_argument("--customer", default="C001")
    ap.add_argument("--session", default="", help="fil de conversation (mémoire, validation humaine)")
    ap.add_argument("question")
    a = ap.parse_args()
    if a.agent != "orchestrator":
        manual6.agent_ask(argparse.Namespace(agent=a.agent, question=a.question, customer=a.customer))
        return 0
    token = manual6.az("account", "get-access-token", "--resource", "https://ai.azure.com", "--query", "accessToken")
    url = f"{manual6.project_endpoint()}/agents/orchestrator/endpoint/protocols/invocations?api-version=v1"
    try:
        with httpx.Client(timeout=300, headers={"Authorization": f"Bearer {token}"}) as http:
            answer, line, errors = ask_orchestrator(http, url, a.customer, a.question, a.session or None)
    except httpx.HTTPError as exc:
        print(manual6.mask(f"Appel impossible : {exc}")[:300], file=sys.stderr)
        return 1
    if answer.strip():
        for text in manual6.readable_lines(plain(answer).strip(), indent=""):
            manual6.say(text)
        print()
    manual6.say(line)
    for e in errors:
        manual6.say(f"cause : {e}"[:200])
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
