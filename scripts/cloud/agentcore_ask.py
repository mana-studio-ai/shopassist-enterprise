"""Question à un runtime AgentCore déployé, en sortie filmable (module 4) : make aws-ask AGENT=orchestrator Q="…".

N'affiche que la réponse et une ligne de trace, par exemple « route nova-micro → a2a orders ok → tool get_tracking ».
Pas d'indicateur de progression, d'identifiant de session, d'ARN ni de numéro de compte. Appel signé en SigV4 avec la
session du poste, comme le font les runtimes entre eux.
"""
from __future__ import annotations

import argparse
import base64
import os
import time
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "core" / "domain"))
sys.path.insert(0, str(ROOT / "scripts" / "aws"))
from shopassist_domain import agentcore  # noqa: E402
from cognito_users import token_for_customer  # noqa: E402

MASK = re.compile(r"\d{12}")
CHARTS = ROOT.parent / "captures" / "aws"      # dossier des captures, à côté du dépôt (hors dépôt)


def short_model(model: str | None) -> str:
    """eu.amazon.nova-micro-v1:0 → nova-micro."""
    if not model:
        return ""
    name = model.split(".")[-1].split(":")[0]
    return re.sub(r"-v\d+$", "", name)


def trace_line(trace: list[dict]) -> str:
    parts = []
    for s in trace:
        step = s.get("step")
        if step == "route":
            parts.append(f"route {short_model(s.get('model')) or 'règles'}")
        elif step == "a2a":
            parts.append(f"a2a {s.get('agent')} {'ok' if s.get('ok') else 'ko'}")
        elif step == "tool":
            refused = " refusé (serveur MCP)" if s.get("refused_by") == "mcp" else ""
            parts.append(f"tool {s.get('name')}{refused}")
        elif step == "decision":
            parts.append(f"décision {s.get('decision', '')}".strip())
        elif step == "policy":
            parts.append(f"policy {s.get('decision')} ({s.get('tool')})")
        elif step in ("human_approval", "guardrail", "degraded"):
            parts.append(step)
        elif step.startswith(("memory.", "code_interpreter.", "sandbox.")):
            extra = s.get("detail") or (duration(s["duration_ms"]) if s.get("duration_ms") is not None else "")
            parts.append(f"{step} {extra}".strip())
    return " → ".join(parts)


def eur(value) -> str:
    return f"{float(value):,.2f}".replace(",", " ").replace(".", ",") + " €"


def pending_line(pending: dict, trace: list[dict]) -> str:
    """Demande mise en attente de validation humaine : montant, commande et limite (étape « decision »)."""
    limit = next((s.get("limit") for s in trace if s.get("step") == "decision" and s.get("limit") is not None), None)
    what = "remboursement" if pending.get("type") == "refund_approval" else "action"
    text = f"En attente d'approbation : {what} de {eur(pending.get('amount', 0))} pour {pending.get('order_id')}"
    return text + (f" (limite {eur(limit)})" if limit is not None else "")


def ask_orchestrator(http: httpx.Client, url: str, customer: str, question: str,
                     session: str | None = None) -> tuple[str, str, list[str]]:
    body = {"customer_id": customer, "question": question, **({"thread_id": session} if session else {})}
    r = http.post(url, json=body)
    r.raise_for_status()
    out = r.json()
    pending = out.get("pending_approval")
    # Tour mis en attente : la trace complète (agent, outil, décision) voyage dans la demande d'approbation.
    trace = (pending.get("trace") if isinstance(pending, dict) else None) or out.get("trace", [])
    if isinstance(pending, dict) and not any(s.get("step") == "route" for s in trace):
        trace = [s for s in out.get("trace", []) if s.get("step") == "route"] + trace
    errors = [f"{s.get('agent') or s.get('step')} : {s.get('error') or s.get('fallback_reason')}"
              for s in trace if s.get("error") or s.get("fallback_reason")]
    answer = out.get("answer") or ""
    if isinstance(pending, dict):
        answer = (answer + "\n\n" if answer else "") + pending_line(pending, trace)
    return answer, trace_line(trace), errors


def ask_agent(agent: str, customer: str, question: str) -> tuple[str, str, list[str]]:
    """Appel A2A direct d'un agent, avec le client de l'orchestrateur (versions 0.3 et 1.0, SigV4, Agent Card)."""
    import asyncio
    from shopassist_orchestrator.a2a_client import AgentUnavailable, call_agent, safe_error
    try:
        r = asyncio.run(call_agent(f"agentcore://{agent}", f"{question} (client {customer})", customer, auth="aws-sigv4"))
    except AgentUnavailable as exc:
        return "", f"a2a {agent} ko", [f"{agent} : {safe_error(str(exc))}"]
    parts = [f"a2a {agent} ok"] + [f"tool {c.get('name')}" for c in r.get("tool_calls") or []]
    parts += [f"{x['step']} {duration(x.get('duration_ms'))}".strip() for x in r.get("steps") or []]
    text = r["text"]
    if r.get("chart_png_base64"):                          # graphique de l'Analyste : enregistré pour le montage
        CHARTS.mkdir(parents=True, exist_ok=True)
        path = CHARTS / f"{agent}-{time.strftime('%Y%m%d-%H%M%S')}.png"
        path.write_bytes(base64.b64decode(r["chart_png_base64"]))
        text = text.replace("Graphique joint (PNG).", f"Graphique enregistré : captures/aws/{path.name}")
    return text, " → ".join(parts), []


def duration(ms) -> str:
    return "" if ms is None else (f"{ms / 1000:.1f} s".replace(".", ",") if ms >= 1000 else f"{int(ms)} ms")


_BOLD = re.compile(r"(\*\*|__)(.+?)\1", re.S)
_ITALIC = re.compile(r"(?<![\w*])\*(?![\s*])(.+?)(?<![\s*])\*(?![\w*])")
_BULLET = re.compile(r"^(\s*)\* ", re.M)


def plain(text: str) -> str:
    """Réponse pour le terminal : sans gras ni italique Markdown (**, __, *), listes gardées (« * » devient « - »)."""
    text = re.sub(r"(?m)^[ \t]{0,3}#{1,6}[ \t]*", "", text)      # titres ### retirés
    text = _BULLET.sub(r"\1- ", text)
    text = _BOLD.sub(r"\2", text)
    return _ITALIC.sub(r"\1", text)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--agent", default="orchestrator")
    ap.add_argument("--customer", default="C001")
    ap.add_argument("--region", default=os.getenv("AWS_REGION", "eu-central-1"))
    ap.add_argument("--session", default="", help="identifiant de conversation (mémoire, module 4.7)")
    ap.add_argument("--role", default="customer", choices=["customer", "operator"],
                    help="operator : demande d'un opérateur (client OPS), pour l'agent Analyste")
    ap.add_argument("question")
    args = ap.parse_args()
    os.environ["AWS_REGION"] = args.region
    if args.role == "operator":
        args.customer = "OPS"
    try:
        arn = agentcore._resolve_arn(args.agent)
    except Exception as exc:
        print(MASK.sub("…", f"Runtime {args.agent} introuvable : {exc}"), file=sys.stderr)
        return 1
    if args.agent != "orchestrator":
        answer, line, errors = ask_agent(args.agent, args.customer, args.question)
    else:
        url = agentcore.runtime_url(arn, mcp=True)       # protocole HTTP : …/invocations?qualifier=DEFAULT
        # SESSION=… : même session AgentCore à chaque appel (mémoire 4.7, évaluation à la demande 5.5)
        headers = {agentcore.SESSION_HEADER: agentcore.session_id(args.session or None),
                   **agentcore.identity_headers(args.customer),
                   "Accept": "application/json"}
        # Module 5.1 : orchestrateur en JWT (make aws-orchestrator-jwt) -> jeton Cognito du client de démo, sinon SigV4
        bearer = token_for_customer(args.customer)
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        auth = {} if bearer else {"auth": agentcore.sigv4_auth(httpx.Auth)()}
        try:
            with httpx.Client(timeout=180, headers=headers, **auth) as http:
                answer, line, errors = ask_orchestrator(http, url, args.customer, args.question, args.session or None)
        except httpx.HTTPError as exc:
            print(MASK.sub("…", f"Appel impossible : {exc}"), file=sys.stderr)
            return 1
    if answer.strip():
        print(MASK.sub("…", plain(answer).strip()))
        print()
    print(MASK.sub("…", line))
    for e in errors:
        print(MASK.sub("…", f"cause : {e}"))
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
