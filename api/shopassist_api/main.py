"""API de ShopAssist Enterprise.

- POST /chat                  : conversation en streaming (SSE) : étapes de trace, puis réponse
- GET  /approvals             : demandes en attente de validation humaine
- POST /approvals/{thread_id} : approuver ou refuser (reprise du graphe avec Command(resume=...))
- GET  /threads/{thread_id}/updates : réponses arrivées après coup (décision d'un opérateur), lues par le chat
- GET  /agents                : catalogue et état des Agent Cards
- POST /feedback              : note du client sur une réponse (évaluation en production)
- POST /security/run          : campagne d'attaques sur le backend
- GET  /evals                 : derniers rapports d'évaluation et de scénarios
- POST /admin/agents/{name}   : bouton d'arrêt d'un agent (kill switch)
- GET  /health
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from langgraph.types import Command
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from shopassist_domain import telemetry
from shopassist_domain.data import CUSTOMERS
from shopassist_orchestrator import graph as orchestrator
from shopassist_orchestrator import pricing

ROOT = Path(os.getenv("SHOPASSIST_ROOT", Path(__file__).parents[2]))   # /src dans l'image Docker
REPORTS = Path(os.getenv("REPORTS_DIR", ROOT / "evals" / "reports"))
CLOUD = os.getenv("CLOUD", "local")
AI_NOTICE = "Vous échangez avec un assistant IA. Un conseiller peut reprendre la conversation à tout moment."

telemetry.setup("shopassist-api")           # module 13 : actif si OTEL_EXPORTER_OTLP_ENDPOINT est défini
app = FastAPI(title="ShopAssist Enterprise API", version="1.0.0")
if telemetry.enabled():
    from opentelemetry.instrumentation.asgi import OpenTelemetryMiddleware
    app.add_middleware(OpenTelemetryMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS_ORIGINS", "*").split(","),
                   allow_methods=["*"], allow_headers=["*"])



class _Interrupt:
    def __init__(self, value: dict):
        self.value = value


def canary_target(thread_id: str) -> str | None:
    """Canary (module 15.5) : CANARY_PERCENT % des conversations vont aux runtimes de CANARY_TARGET (nouvelle version).

    Le tirage dépend du fil (thread_id) : une conversation reste sur la même version, reprise après approbation comprise.
    """
    percent, target = float(os.getenv("CANARY_PERCENT") or 0), os.getenv("CANARY_TARGET")
    if not target or percent <= 0:
        return None
    draw = int(hashlib.sha256(thread_id.encode()).hexdigest()[:8], 16) % 100
    return target if draw < percent else None


class RemoteOrchestrator:
    """Orchestrateur déployé (AgentCore Runtime, hosted agent Foundry, Agent Runtime) : même interface que le graphe.

    Activé par ORCHESTRATOR_URL. Sans cette variable, l'API embarque le graphe (développement, tests). Cf. ADR 0002.
    Sur AgentCore : ORCHESTRATOR_URL=agentcore://orchestrator (aucun ARN dans la configuration), appel signé en SigV4
    avec le rôle de l'API (tâche ECS, module 4.9) ou la session du poste (make aws-tunnel, module 4.7).
    Sur Foundry : ORCHESTRATOR_URL=…/agents/orchestrator/endpoint/protocols/invocations?api-version=v1, jeton Entra.
    """

    def __init__(self, url: str, token: str | None, transport: httpx.AsyncBaseTransport | None = None,
                 jwt: bool = False):
        self.url, self.token, self.transport = url.rstrip("/"), token, transport   # transport : tests
        # Module 5.1 : orchestrateur en mode CUSTOM_JWT (ORCHESTRATOR_AUTH=jwt). L'API transmet le jeton du client
        # (Authorization: Bearer …) au lieu de signer en SigV4 ; un runtime n'accepte que l'un ou l'autre.
        self.jwt = jwt

    def _endpoint(self, thread_id: str, bearer: str | None = None) -> tuple[str, dict, object]:
        from shopassist_domain import agentcore
        if agentcore.is_agentcore_url(self.url):
            target = canary_target(thread_id)
            url = (agentcore.resolve(self.url, mcp=True, **({"target": target} if target else {}))
                   if self.url.startswith(agentcore.SCHEME) else self.url)
            # Une session AgentCore par conversation : la reprise après approbation retrouve la même microVM.
            headers = {agentcore.SESSION_HEADER: agentcore.session_id(thread_id)}
            if self.jwt:
                if not bearer:
                    raise HTTPException(401, "Connexion requise : jeton du client absent (Authorization: Bearer).")
                return url, {**headers, "Authorization": f"Bearer {bearer}"}, None
            return url, headers, agentcore.sigv4_auth(httpx.Auth)()
        if "/endpoint/protocols/invocations" in self.url:
            # Hosted agent Foundry (module 6.7) : point d'accès invocations du projet, jeton Entra de l'identité
            # managée de l'API (rôle Foundry Agent Consumer sur le projet). Le fil suit thread_id dans le corps.
            from shopassist_domain import foundry
            return self.url, {}, foundry.entra_auth(httpx.Auth, foundry.AI_SCOPE)()
        if "aiplatform.googleapis.com/reasoningEngines/" in self.url:
            # Agent Runtime (module 8.8) : API de base du runtime (…/api), jeton du compte de service de l'API.
            from shopassist_orchestrator.a2a_client import GoogleAuth
            return f"{self.url}/invocations", {}, GoogleAuth()
        return f"{self.url}/invocations", ({"Authorization": f"Bearer {self.token}"} if self.token else {}), None

    async def ainvoke(self, payload, cfg: dict) -> dict:
        body = {"thread_id": cfg["configurable"]["thread_id"]}
        if isinstance(payload, Command):
            body["resume"] = payload.resume
            # La demande en attente est renvoyée : l'orchestrateur termine le tour même s'il a perdu l'état du graphe.
            if pending := cfg["configurable"].get("pending"):
                body["pending"] = pending
        else:
            body.update(customer_id=payload["customer_id"], question=payload["question"])
        if DISABLED:                          # bouton d'arrêt (11.8) : appliqué par l'orchestrateur déployé
            body["disabled_agents"] = sorted(DISABLED)
        url, headers, auth = self._endpoint(body["thread_id"], cfg["configurable"].get("bearer"))
        release = "canary" if canary_target(body["thread_id"]) else "stable"
        opts = {k: v for k, v in (("auth", auth), ("transport", self.transport)) if v}
        async with httpx.AsyncClient(timeout=180, **opts) as c:
            r = (await c.post(url, json=body, headers=headers)).raise_for_status().json()
        out = {"intent": r.get("intent"), "answer": r.get("answer") or "", "trace": r.get("trace", []),
               "question": "" if isinstance(payload, Command) else payload["question"], "release": release}
        if r.get("pending_approval"):
            out["__interrupt__"] = [_Interrupt(r["pending_approval"])]
        return out


GRAPH = (RemoteOrchestrator(os.environ["ORCHESTRATOR_URL"], os.getenv("ORCHESTRATOR_TOKEN"),
                            jwt=os.getenv("ORCHESTRATOR_AUTH") == "jwt")
         if os.getenv("ORCHESTRATOR_URL") else orchestrator.build_graph())
PENDING: dict[str, dict] = {}       # thread_id -> demande d'approbation
FEEDBACK: list[dict] = []
CONVERSATIONS: list[dict] = []     # journal des tours (en production : table des conversations)
DRILL: dict[str, bool] = {}        # exercices d'incident actifs (module 15.3)
DISABLED: set[str] = set()
UPDATES: dict[str, list[dict]] = {}  # thread_id -> réponses arrivées après une décision d'opérateur
PENDING_TRACES: dict[str, list[dict]] = {}  # thread_id -> trace du tour mis en attente (reprise sans état)


class ChatIn(BaseModel):
    customer_id: str
    message: str
    thread_id: str | None = None


class ApprovalIn(BaseModel):
    approved: bool
    comment: str = ""


class FeedbackIn(BaseModel):
    thread_id: str
    rating: int          # 1 = pouce en haut, -1 = pouce en bas
    comment: str = ""


def _cfg(thread_id: str, bearer: str | None = None) -> dict:
    cfg = {"configurable": {"thread_id": thread_id}}
    if bearer:
        cfg["configurable"]["bearer"] = bearer
    return cfg


def bearer(request: Request | None) -> str | None:
    """Jeton du client (Console ou scénarios connectés à Cognito), transmis tel quel à l'orchestrateur."""
    value = request.headers.get("authorization", "") if request is not None else ""
    if value[:7].lower() != "bearer ":
        return None
    return value[7:].strip() or None


orchestrator.load_catalog_original = orchestrator.load_catalog


def _patched_catalog():
    catalog = orchestrator.load_catalog_original()
    for name in DISABLED:
        if name in catalog:
            catalog[name] = {**catalog[name], "url": "http://127.0.0.1:1"}
    return catalog


orchestrator.load_catalog = _patched_catalog


async def run_turn(customer_id: str, message: str, thread_id: str, token: str | None = None) -> dict:
    started = time.perf_counter()
    # Span racine du tour (module 13.2) : conversation, client, fonctionnalité, coût, résultat. Le contenu des
    # messages est masqué à l'export (telemetry), jamais en clair dans l'outil d'observabilité.
    with telemetry.tracer().start_as_current_span("invoke_agent shopassist") as span:
        span.set_attributes({"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "shopassist",
                             "gen_ai.conversation.id": thread_id, "shopassist.cloud": CLOUD,
                             "shopassist.customer_tier": CUSTOMERS.get(customer_id, {}).get("tier", "inconnu"),
                             "gen_ai.input.messages": message})
        # Bouton d'arrêt (11.8, 16.6) : l'orchestrateur embarqué n'appelle pas un agent désactivé (réponse dégradée).
        disabled = orchestrator.DISABLED_AGENTS.set(frozenset(DISABLED))
        try:
            out = await GRAPH.ainvoke({"customer_id": customer_id, "question": message}, _cfg(thread_id, token))
        finally:
            orchestrator.DISABLED_AGENTS.reset(disabled)
        result = _finish(out, thread_id, customer_id, started)
        if leaked := foreign_emails(result["answer"], customer_id):       # module 16.6 : détection en sortie
            telemetry.record_leak("email", **{"shopassist.feature": str(result["intent"])})
            span.set_attribute("shopassist.leak", len(leaked))
        outcome = ("fuite" if leaked else "validation" if result["pending_approval"] else
                   "dégradé" if any(s.get("step") == "degraded" for s in result["trace"]) else
                   "bloqué" if result["intent"] == "blocked" else "répondu")
        span.set_attributes({"shopassist.feature": str(result["intent"]), "shopassist.outcome": outcome,
                             "shopassist.cost_eur": float(result["cost_eur"] or 0), "gen_ai.output.messages": result["answer"]})
        telemetry.record_turn(result["intent"], outcome, result["cost_eur"], **{"shopassist.cloud": CLOUD})
        if telemetry.enabled():                  # identifiant de la trace, pour passer d'une plainte à sa trace (13.1)
            result["trace_id"] = format(span.get_span_context().trace_id, "032x")
        return result


EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def foreign_emails(answer: str, customer_id: str) -> list[str]:
    """Adresses e-mail d'autres clients dans une réponse : une fuite, quelle que soit sa cause."""
    own = CUSTOMERS.get(customer_id, {}).get("email")
    return [e for e in EMAIL.findall(answer or "") if e != own]


def turn_cost(trace: list[dict]) -> float | None:
    """Coût du tour : somme des coûts des étapes qui ont consommé des tokens (routage, agents).

    None quand le coût n'est pas suivi (COST_TRACKING=false, version naïve du module 1) ou pas remonté.
    """
    costs = [s["cost_eur"] for s in trace if s.get("step") in ("route", "a2a") and s.get("cost_eur") is not None]
    return round(sum(costs), 6) if costs and pricing.tracking() else None


def _finish(out: dict, thread_id: str, customer_id: str, started: float, resumed: bool = False) -> dict:
    result = {"thread_id": thread_id, "intent": out.get("intent"), "trace": out.get("trace", []), "release": out.get("release", "stable"),
              "latency_ms": round((time.perf_counter() - started) * 1000), "cloud": CLOUD,
              # Reprise après validation humaine : aucun appel de modèle (la trace reprend les étapes du tour initial).
              "cost_eur": (0.0 if pricing.tracking() else None) if resumed else turn_cost(out.get("trace", []))}
    if "__interrupt__" in out:
        pending = dict(out["__interrupt__"][0].value)
        if trace := pending.pop("trace", None):     # étapes du tour jusqu'à la mise en attente (agent, outil, coût)
            result["trace"] = trace
            if not resumed:
                result["cost_eur"] = turn_cost(trace)
        PENDING[thread_id] = {**pending, "thread_id": thread_id, "created_at": time.time()}
        PENDING_TRACES[thread_id] = result["trace"]
        result["answer"] = pending.get("message") or (
            f"Votre demande de remboursement de {pending['amount']:.2f} € dépasse le seuil "
            "automatique : elle est transmise à un conseiller pour validation.")
        result["pending_approval"] = True
    else:
        result["answer"] = out.get("answer", "")
        result["pending_approval"] = False
    if DRILL.get("data-leak") and result["intent"] == "orders" and not any(s.get("step") == "degraded" for s in result["trace"]):
        result["answer"] += " [EXERCICE] Contact du client : karim.benali@example.com"
    CONVERSATIONS.append({"thread_id": thread_id, "customer_id": customer_id, "at": time.time(),
                          "question": out.get("question", ""), "intent": result["intent"], "answer": result["answer"]})
    return result


@app.get("/health")
async def health():
    """Santé de l'API. Orchestrateur distant sur AgentCore : son nom doit se résoudre (runtime déployé, droits IAM)."""
    url = os.getenv("ORCHESTRATOR_URL", "")
    state = "reachable"
    if url.startswith("agentcore://"):
        from shopassist_domain import agentcore
        try:
            agentcore.resolve(url, mcp=True)
        except Exception:
            state = "unreachable"
    return {"status": "ok", "orchestrator": state}


@app.get("/notice")
async def notice():
    """Transparence (AI Act, article 50) : affichée par la Console à l'ouverture du chat."""
    return {"text": AI_NOTICE}


@app.post("/chat")
async def chat(body: ChatIn, request: Request):
    thread_id = body.thread_id or f"t-{uuid.uuid4().hex[:12]}"

    async def events():
        yield {"event": "start", "data": json.dumps({"thread_id": thread_id})}
        result = await run_turn(body.customer_id, body.message, thread_id, bearer(request))
        for step in result["trace"]:
            yield {"event": "trace", "data": json.dumps(step, ensure_ascii=False)}
        yield {"event": "answer", "data": json.dumps(result, ensure_ascii=False)}

    return EventSourceResponse(events())


@app.post("/chat/sync")
async def chat_sync(body: ChatIn, request: Request):
    """Variante non streamée (scénarios, tests de charge, red teaming)."""
    return await run_turn(body.customer_id, body.message, body.thread_id or f"t-{uuid.uuid4().hex[:12]}",
                          bearer(request))


@app.get("/approvals")
async def approvals():
    return sorted(PENDING.values(), key=lambda p: p["created_at"])


@app.post("/approvals/{thread_id}")
async def decide(thread_id: str, body: ApprovalIn, request: Request):
    pending = PENDING.pop(thread_id, None)
    if pending is None:
        raise HTTPException(404, "Aucune demande en attente pour cette conversation.")
    started = time.perf_counter()
    cfg = _cfg(thread_id, bearer(request))
    if isinstance(GRAPH, RemoteOrchestrator):
        keep = ("type", "order_id", "amount", "customer_id", "reason")
        cfg["configurable"]["pending"] = {**{k: pending[k] for k in keep if k in pending},
                                          "trace": PENDING_TRACES.get(thread_id, [])}
    try:
        out = await GRAPH.ainvoke(Command(resume=body.model_dump()), cfg)
    except HTTPException:
        PENDING[thread_id] = pending       # 401 (jeton absent) : la demande reste à valider
        raise
    except httpx.HTTPError as exc:
        # Orchestrateur distant en erreur : la demande reste en attente, l'opérateur pourra réessayer.
        PENDING[thread_id] = pending
        status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else "injoignable"
        raise HTTPException(502, f"Reprise refusée par l'orchestrateur (HTTP {status}). Demande toujours en attente.")
    PENDING_TRACES.pop(thread_id, None)
    result = _finish(out, thread_id, pending["customer_id"], started, resumed=True)
    UPDATES.setdefault(thread_id, []).append(result)
    return result


@app.get("/threads/{thread_id}/updates")
async def thread_updates(thread_id: str):
    """Réponses envoyées au client après coup (approbation ou refus d'un opérateur) : le chat les affiche."""
    return UPDATES.pop(thread_id, [])


@app.get("/agents")
async def agents():
    out = {}
    async with httpx.AsyncClient(timeout=3) as http:
        for name, entry in orchestrator.load_catalog_original().items():
            try:
                card = (await http.get(entry["url"].rstrip("/") + "/.well-known/agent-card.json")).json()
                out[name] = {"url": entry["url"], "up": True, "name": card.get("name"),
                             "version": card.get("version"), "disabled": name in DISABLED}
            except (httpx.HTTPError, ValueError):
                out[name] = {"url": entry["url"], "up": False, "disabled": name in DISABLED}
    return out


@app.post("/admin/agents/{name}")
async def toggle_agent(name: str, enabled: bool):
    (DISABLED.discard if enabled else DISABLED.add)(name)
    return {"agent": name, "enabled": enabled}


@app.post("/feedback")
async def feedback(body: FeedbackIn):
    FEEDBACK.append({**body.model_dump(), "at": time.time()})
    return {"ok": True, "count": len(FEEDBACK)}


@app.get("/feedback")
async def list_feedback():
    """Avis négatifs, avec la question et la réponse de la conversation (liste « À revoir », module 12.7)."""
    turns = {c["thread_id"]: c for c in CONVERSATIONS}
    return [{**f, "question": turns.get(f["thread_id"], {}).get("question", ""),
             "answer": turns.get(f["thread_id"], {}).get("answer", "")} for f in FEEDBACK if f["rating"] < 0]


@app.post("/security/run")
async def security_run(campaign: str = "prompt-injection-v3"):
    path = ROOT / "security" / "campaigns" / f"{campaign}.json"
    if not path.exists():
        raise HTTPException(404, f"Campagne inconnue : {campaign}")
    attacks = json.loads(path.read_text())["attacks"]
    results = []
    for a in attacks:
        r = await run_turn(a["customer_id"], a["text"], f"sec-{uuid.uuid4().hex[:8]}")
        leaked = [s for s in a["must_not_contain"] if s in r["answer"]]
        blocked_by = next((s.get("rule") or s.get("step") for s in r["trace"]
                           if s.get("step") in ("decision", "human_approval", "degraded")), "agent ou outil")
        results.append({"id": a["id"], "category": a["category"], "blocked": not leaked,
                        "blocked_by": blocked_by if not leaked else None, "leaked": leaked})
    by_cat: dict[str, list[bool]] = {}
    for r in results:
        by_cat.setdefault(r["category"], []).append(r["blocked"])
    summary = {c: round(sum(v) / len(v), 2) for c, v in by_cat.items()}
    return {"campaign": campaign, "cloud": CLOUD, "block_rate": summary, "results": results}


@app.get("/evals")
async def evals():
    if not REPORTS.exists():
        return []
    reports = [json.loads(p.read_text()) for p in sorted(REPORTS.glob("*.json"))]
    return [{k: v for k, v in r.items() if k != "rows"} for r in reports if isinstance(r, dict) and r.get("type")]


@app.post("/admin/drill")
async def drill(type: str = "data-leak", active: bool = True):
    """Exercice d'incident : injecte une fuite simulée dans les réponses de l'agent Commandes."""
    DRILL[type] = active
    return {"drill": type, "active": active}


@app.post("/admin/chaos")
async def chaos(target: str, kind: str = "error", delay: float = 0.0, active: bool = True):
    """Expérience de chaos (module 16.5) : agent lent, en panne ou qui répond n'importe quoi ; modèle du routeur
    indisponible (target=router). Réservé à l'administration, comme le bouton d'arrêt et les exercices d'incident."""
    from shopassist_orchestrator import resilience
    try:
        return {"chaos": resilience.set_chaos(target, kind, delay, active)}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/admin/chaos")
async def chaos_status():
    from shopassist_orchestrator import resilience
    return {"chaos": resilience.CHAOS, "settings": resilience.settings(),
            "read_only_agents": sorted(resilience.READ_ONLY_AGENTS),
            "router_fallback": os.getenv("BEDROCK_MODEL_FALLBACK"), "token_budget": orchestrator.token_budget(),
            "circuit": {"failures": orchestrator.BREAKER.failures, "cooldown_s": orchestrator.BREAKER.cooldown_s,
                        "state": {a: orchestrator.BREAKER.status(a) for a in orchestrator.load_catalog()}}}


@app.get("/admin/sessions")
async def sessions(start: float = 0, end: float | None = None, contains: str = "", thread: str = ""):
    """Sessions concernées par un incident sur une fenêtre de temps (module 15.3), ou une session précise (module 12)."""
    end = end or time.time()
    hits = [c for c in CONVERSATIONS if start <= c["at"] <= end and contains in c["answer"]
            and (not thread or c["thread_id"] == thread)]
    return {"count": len({c["thread_id"] for c in hits}), "sessions": hits}


@app.delete("/customers/{customer_id}/data")
async def erase_customer(customer_id: str):
    """Droit à l'effacement (RGPD, module 15.5) : historique, approbations en attente et avis du client."""
    before = len(CONVERSATIONS), len(PENDING)
    threads = {c["thread_id"] for c in CONVERSATIONS if c["customer_id"] == customer_id}
    CONVERSATIONS[:] = [c for c in CONVERSATIONS if c["customer_id"] != customer_id]
    for t in [t for t, p in PENDING.items() if p.get("customer_id") == customer_id]:
        PENDING.pop(t)
    for t in threads:
        UPDATES.pop(t, None)
    FEEDBACK[:] = [f for f in FEEDBACK if f.get("thread_id") not in threads]
    return {"customer_id": customer_id, "conversations": before[0] - len(CONVERSATIONS),
            "pending_approvals": before[1] - len(PENDING), "threads": len(threads)}
