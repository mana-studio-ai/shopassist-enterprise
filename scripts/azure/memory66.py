"""Vidéo 6.6 : Foundry Memory (préversion) pour l'orchestrateur hébergé.

    make azure-memory                 # magasin shopassist-memory (profil + résumés), rôle du projet, variable azd
    make azure-chat USER=sarah        # client terminal : chaque lancement ouvre une nouvelle session
    make azure-chat USER=sarah Q="…"  # une seule question, puis fin de la session
    make azure-memories USER=sarah    # souvenirs retenus pour ce client (portée = identifiant client)
    make azure-memory-reset USER=sarah

Sorties courtes, sans GUID ni URL. Jeton Entra de la session az (aucune clé).
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[1] / "cloud"))
import manual6  # noqa: E402
from manual6 import ACCOUNT, PROJECT, RG, az, say  # noqa: E402

ROOT = Path(__file__).parents[2]
STORE = "shopassist-memory"
API = "2025-11-15-preview"
CUSTOMERS = {"sarah": ("C001", "Sarah Martin"), "karim": ("C002", "Karim Benali"),
             "lea": ("C003", "Léa"), "thomas": ("C004", "Thomas")}


def customer(user: str) -> tuple[str, str]:
    return CUSTOMERS.get(user.lower(), (user, user))


def call(method: str, path: str, body: dict | None = None, ok404: bool = False, params: dict | None = None):
    token = az("account", "get-access-token", "--resource", "https://ai.azure.com", "--query", "accessToken")
    r = httpx.request(method, f"{manual6.project_endpoint()}{path}", params={"api-version": API, **(params or {})},
                      json=body, timeout=120, headers={"Authorization": f"Bearer {token}"})
    if ok404 and r.status_code == 404:
        return None
    if r.status_code >= 400:
        try:
            err = r.json()
            detail = (err.get("error") or {}).get("message") if isinstance(err.get("error"), dict) else None
            detail = detail or err.get("detail") or err.get("title") or ""
        except ValueError:
            detail = r.text[:200]
        raise SystemExit(f"Foundry Memory {r.status_code} : {manual6.mask(str(detail))[:200]}")   # sans traceId
    return r.json() if r.content else {}


def create(_a) -> None:
    if call("get", f"/memory_stores/{STORE}", ok404=True):
        say(f"= Magasin de mémoire {STORE} : déjà en place")
    else:
        call("post", "/memory_stores", {
            "name": STORE, "description": "Mémoire des clients ShopAssist (préférences, résumés de conversation)",
            "definition": {"kind": "default", "chat_model": "chat-small-eu", "embedding_model": "embed-eu",
                           "options": {"user_profile_enabled": True, "chat_summary_enabled": True,
                                       "default_ttl_seconds": 2592000,
                                       "user_profile_details": "Rédige chaque souvenir en français, en une phrase "
                                       "courte. Retiens les préférences de livraison et de contact du client. Ne retiens "
                                       "jamais de décision de remboursement, de droit ni de donnée bancaire."}}})
        say(f"+ Magasin de mémoire {STORE} : profil client et résumés, chat-small-eu + embed-eu, 30 jours")
    # Extraction des souvenirs par l'identité managée du projet (prérequis documenté : Foundry User sur la ressource)
    account = az("cognitiveservices", "account", "show", "-n", ACCOUNT, "-g", RG, "--query", "id")
    principal = az("resource", "show", "--ids", f"{account}/projects/{PROJECT}", "--query", "identity.principalId")
    if not az("role", "assignment", "list", "--assignee", principal, "--role", "Foundry User", "--scope", account,
              "--query", "[0].id"):
        az("role", "assignment", "create", "--assignee-object-id", principal, "--assignee-principal-type",
           "ServicePrincipal", "--role", "Foundry User", "--scope", account)
        say("+ Identité du projet : Foundry User sur la ressource (extraction des souvenirs)")
    subprocess.run(["azd", "env", "set", "MEMORY_STORE_NAME", STORE], cwd=ROOT, check=True, capture_output=True)
    say("Orchestrateur relié au magasin au prochain make azure-agents-deploy (variable MEMORY_STORE_NAME)")


def memories(a) -> None:
    cid, name = customer(a.user)
    data = call("post", f"/memory_stores/{STORE}/items:list", {"scope": cid}) or {}   # POST + corps JSON (415 en GET)
    items = data.get("data") or data.get("value") or data.get("items") or []
    say(f"Mémoire de {name} ({cid}) : {len(items)} souvenir{'s' if len(items) > 1 else ''}")
    for it in items[:10]:
        item = it.get("memory_item") or it
        kind = {"user_profile": "profil", "chat_summary": "résumé", "procedural": "procédure"}.get(
            str(item.get("kind") or ""), "souvenir")
        for i, line in enumerate(textwrap.wrap(str(item.get("content", "")), 80) or [""]):
            say(f"  {kind[:14]:<14}  {line}" if i == 0 else f"  {'':<14}  {line}")


def reset(a) -> None:
    cid, name = customer(a.user)
    call("post", f"/memory_stores/{STORE}:delete_scope", {"scope": cid})
    say(f"Mémoire de {name} ({cid}) effacée")


def chat(a) -> None:
    """Client terminal : nouvelle session à chaque lancement ; la mémoire relie les sessions d'un même client."""
    from agentcore_ask import ask_orchestrator, plain
    cid, name = customer(a.user)
    session = f"chat-{cid}-{int(time.time())}"
    url = f"{manual6.project_endpoint()}/agents/orchestrator/endpoint/protocols/invocations?api-version=v1"
    say(f"Nouvelle session — {name} ({cid})." + ("" if a.q else " « exit » pour quitter."))
    pending = [a.q] if a.q else None         # Q="…" : une question, puis fin de session (commande filmée)
    while True:
        if pending is not None:
            if not pending:
                break
            msg = pending.pop().strip()
            print(f"> {msg}")
        else:
            try:
                msg = input("> ").strip()
            except EOFError:
                print()
                break
            if not sys.stdin.isatty():       # questions envoyées par un tube : on les réaffiche
                print(msg)
        if msg in ("exit", "quit", ""):
            break
        token = az("account", "get-access-token", "--resource", "https://ai.azure.com", "--query", "accessToken")
        with httpx.Client(timeout=300, headers={"Authorization": f"Bearer {token}"}) as http:
            answer, line, _errors = ask_orchestrator(http, url, cid, msg, session)
        for text in manual6.readable_lines(plain(answer).strip() or "(pas de réponse)", indent=""):
            say(text)
        mem = [p for p in line.split(" → ") if p.startswith("memory.")]
        if mem:
            say("  [" + " · ".join(mem) + "]")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("create").set_defaults(fn=create)
    for name, fn in {"list": memories, "reset": reset, "chat": chat}.items():
        p = sub.add_parser(name)
        p.add_argument("--user", default="sarah")
        if name == "chat":
            p.add_argument("--q", default="")
        p.set_defaults(fn=fn)
    a = ap.parse_args()
    a.fn(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
