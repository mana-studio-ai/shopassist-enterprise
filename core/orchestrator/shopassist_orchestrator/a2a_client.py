"""Appels A2A sortants de l'orchestrateur (a2a-sdk 1.3, compatible avec les agents en protocole 0.3)."""
from __future__ import annotations

import json
import re
import time

import httpx
from google.protobuf.json_format import MessageToDict
from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
from shopassist_domain import agentcore
from a2a.helpers.proto_helpers import get_message_text, get_artifact_text, new_text_message
from a2a.types import Role, SendMessageRequest, TaskState


def task_text(task) -> list[str]:
    """Texte de réponse d'une tâche A2A : artefacts, sinon message de statut, sinon dernier message de l'agent.

    Les SDK ne rangent pas la réponse au même endroit (Strands : artefacts ; Agent Framework : historique).
    Un artefact streamé arrive en plusieurs parties : elles se suivent sans séparateur.
    """
    texts = [t for t in (get_artifact_text(a, delimiter="") for a in task.artifacts) if t]
    if texts:                                   # un artefact de données seul (tool_calls) ne compte pas
        return texts
    if task.status.HasField("message"):
        return [get_message_text(task.status.message)]
    agent_msgs = [m for m in task.history if m.role == Role.ROLE_AGENT]
    return [get_message_text(agent_msgs[-1])] if agent_msgs else []


def _short(value, limit: int = 300) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "…"


def _as_dict(value) -> dict:
    """Les métadonnées ADK arrivent en objet ou en texte JSON selon le champ."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def task_data(task) -> dict:
    """Outils appelés, tokens et modèle d'une tâche A2A.

    Strands les joint dans un artefact de données `tool_calls`, Agent Framework dans les métadonnées de la tâche
    (`shopassist_trace`) ; l'ADK publie ses
    function_call / function_response dans l'historique, ses tokens et son modèle dans les métadonnées de la tâche.
    """
    out: dict = {}
    for artifact in task.artifacts:
        for part in artifact.parts:
            if part.HasField("data"):
                value = MessageToDict(part.data)
                if isinstance(value, dict):
                    out.update(value)
    calls: list[dict] = []
    for message in task.history:
        if message.role != Role.ROLE_AGENT:
            continue
        for part in message.parts:
            if not part.HasField("data"):
                continue
            kind = (MessageToDict(part.metadata) if part.HasField("metadata") else {}).get("adk_type")
            value = MessageToDict(part.data)
            if not isinstance(value, dict):
                continue
            if kind == "function_call":
                calls.append({"id": value.get("id"), "name": value.get("name"), "args": value.get("args", {})})
            elif kind == "function_response":
                call = next((c for c in reversed(calls) if value.get("id") and c["id"] == value.get("id")), None) \
                    or next((c for c in reversed(calls) if c["name"] == value.get("name") and "output" not in c), None)
                if call is not None:
                    response = dict(value.get("response") or {})
                    if "elapsed_ms" in response:
                        call["latency_ms"] = response.pop("elapsed_ms")
                    call["output"] = _short(response)
    if calls and "tool_calls" not in out:
        out["tool_calls"] = [{k: v for k, v in c.items() if k != "id"} | {"customer_filter": c["args"].get("customer_id")}
                             for c in calls]
    meta = MessageToDict(task.metadata) if task.HasField("metadata") else {}
    for key, value in _as_dict(meta.get("shopassist_trace")).items():       # Agent Framework
        out.setdefault(key, value)
    u = _as_dict(meta.get("adk_usage_metadata"))
    if u and "usage" not in out:
        out["usage"] = {"inputTokens": int(u.get("promptTokenCount") or 0),
                        "outputTokens": int(u.get("candidatesTokenCount") or 0)}
    if (model := _as_dict(meta.get("adk_custom_metadata")).get("model")) and "model" not in out:
        out["model"] = model
    return out


class AgentUnavailable(Exception):
    """L'agent n'a pas répondu (timeout, refus d'accès, panne) ou sa tâche a échoué."""


_SECRETS = [(re.compile(r"\d{12}"), "…"),                                  # numéro de compte AWS
            (re.compile(r"(Credential|Signature|Security-Token|Authorization)[=:]\s*\S+", re.I), r"\1=…"),
            (re.compile(r"(?i)(bearer|token)\s+[A-Za-z0-9._~+/=-]{12,}"), r"\1 …")]


def safe_error(text: str, limit: int = 300) -> str:
    """Message d'erreur montrable dans la trace : sans numéro de compte, signature ni jeton, et tronqué."""
    for pattern, repl in _SECRETS:
        text = pattern.sub(repl, text)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "…"


SigV4 = agentcore.sigv4_auth(httpx.Auth)
AI_SCOPE = "https://ai.azure.com/.default"     # audience des points d'accès A2A des hosted agents Foundry
ENTRA_AUTHS = ("entra", "entra-federated")       # carte versionnée Foundry, client dans les métadonnées
GOOGLE_AUTHS = ("gcp-oauth", "gcp-wif")
CLOUD_AUTHS = ("aws-sigv4", *ENTRA_AUTHS, *GOOGLE_AUTHS)


def agent_http_client(url: str, customer_id: str, timeout_s: float, auth: str | None = None) -> tuple[str, httpx.AsyncClient]:
    """URL réelle et client HTTP d'un agent. Sur AgentCore (`agentcore://…` ou `auth: aws-sigv4`) : URL du runtime,
    signature SigV4 (rôle d'exécution de l'orchestrateur) et identifiant de session AgentCore."""
    headers = agentcore.identity_headers(customer_id)
    if auth == "aws-sigv4" or agentcore.is_agentcore_url(url):
        headers[agentcore.SESSION_HEADER] = agentcore.session_id()
        if token := agentcore.user_token.get():     # jeton du client final (module 5.1), pour la passerelle
            headers[agentcore.USER_TOKEN_HEADER] = token
        return agentcore.resolve(url), httpx.AsyncClient(headers=headers, timeout=timeout_s, auth=SigV4())
    if auth == "entra":       # hosted agent Foundry (module 6.5) : jeton Entra de l'identité de l'orchestrateur
        from shopassist_domain import foundry
        return url, httpx.AsyncClient(headers=headers, timeout=timeout_s,
                                      auth=foundry.entra_auth(httpx.Auth, AI_SCOPE)())
    if auth == "entra-federated":   # multi-cloud (module 10.2) : jeton AWS échangé contre un jeton Entra
        from .federation import EntraFederatedAuth
        return url, httpx.AsyncClient(headers=headers, timeout=timeout_s, auth=EntraFederatedAuth(AI_SCOPE))
    if auth == "gcp-oauth":   # Agent Runtime (module 8.5) : jeton OAuth du compte de service de l'orchestrateur
        return url, httpx.AsyncClient(headers=headers, timeout=timeout_s, auth=GoogleAuth())
    if auth == "gcp-wif":     # multi-cloud (module 10.2) : jeton AWS échangé par Workload Identity Federation
        from .federation import GcpFederatedAuth
        return url, httpx.AsyncClient(headers=headers, timeout=timeout_s, auth=GcpFederatedAuth())
    return url, httpx.AsyncClient(headers=headers, timeout=timeout_s)


class GoogleAuth(httpx.Auth):
    """En-tête Authorization: Bearer <jeton Google>, renouvelé avant expiration (google-auth)."""

    def auth_flow(self, request):
        from shopassist_domain import gemini
        request.headers["Authorization"] = f"Bearer {gemini.token()}"
        yield request


FOUNDRY_CARD_PATH = "agentCard/v1.0"   # hosted agents Foundry : carte versionnée (pas de /.well-known/ non versionné)


async def make_client(url: str, http: httpx.AsyncClient, pin_url: bool, auth: str | None = None):
    """Client A2A. Sur AgentCore, l'Agent Card annonce l'adresse interne du conteneur (http://127.0.0.1:9000/) :
    on la remplace par l'URL du runtime, seule joignable (et signée). Sur Foundry, la carte est servie par la
    passerelle à …/protocols/a2a/agentCard/v1.0 (exige les protocoles a2a et responses sur le point d'accès)."""
    resolver = A2ACardResolver(http, url, FOUNDRY_CARD_PATH) if auth in ENTRA_AUTHS else A2ACardResolver(http, url)
    card = await resolver.get_agent_card()
    if pin_url:
        for interface in card.supported_interfaces:
            interface.url = url
    return ClientFactory(ClientConfig(httpx_client=http, streaming=False)).create(card)


async def call_agent(url: str, text: str, customer_id: str, timeout_s: float | None = None, auth: str | None = None) -> dict:
    """Envoie un message à un agent A2A et renvoie son texte, la latence et le protocole utilisé.

    En local, l'identité du client voyage dans l'en-tête x-customer-id. Sur AgentCore, l'appel est signé (SigV4) et
    l'identité passe aussi dans l'en-tête X-Amzn-Bedrock-AgentCore-Runtime-Custom-Customer-Id (liste blanche).
    """
    if auth in ("gcp-adk", "gcp-adk-wif"):
        return await call_adk_rest(url, text, customer_id, timeout_s or 120.0, federated=auth == "gcp-adk-wif")
    started = time.perf_counter()
    if timeout_s is None:     # AgentCore, Foundry : le premier appel démarre l'agent appelé (démarrage à froid)
        timeout_s = 120.0 if (auth in CLOUD_AUTHS or agentcore.is_agentcore_url(url)) else 30.0
    target, http = url, None
    try:
        target, http = agent_http_client(url, customer_id, timeout_s, auth)
        client = await make_client(target, http, pin_url=target != url or auth in CLOUD_AUTHS, auth=auth)
        message = new_text_message(text, role=Role.ROLE_USER)
        if auth in (*ENTRA_AUTHS, *GOOGLE_AUTHS):   # Foundry, Agent Runtime : en-têtes x-* non relayés -> client dans les métadonnées
            message.metadata.update({"customer_id": customer_id})
        request = SendMessageRequest(message=message)
        parts: list[str] = []
        data: dict = {}
        async for event in client.send_message(request):
            if event.HasField("message"):
                parts.append(get_message_text(event.message))
                for part in event.message.parts:      # données jointes (Analyste : étapes, graphique)
                    if part.HasField("data") and isinstance(value := MessageToDict(part.data), dict):
                        data.update(value)
            elif event.HasField("task"):
                if event.task.status.state == TaskState.TASK_STATE_FAILED:
                    detail = " ".join(task_text(event.task)) or "tâche en échec"
                    raise AgentUnavailable(f"l'agent a échoué : {detail}")
                parts.extend(task_text(event.task))
                data.update(task_data(event.task))
        return {"text": "\n".join(p for p in parts if p).strip(),
                "latency_ms": round((time.perf_counter() - started) * 1000),
                "tool_calls": data.get("tool_calls", []), "usage": data.get("usage", {}), "model": data.get("model"),
                "steps": data.get("steps", []), "chart_png_base64": data.get("chart_png_base64"),
                **({"decision": data["decision"]} if isinstance(data.get("decision"), dict) else {})}
    except AgentUnavailable:
        raise
    except Exception as exc:  # timeouts, 401/403, connexion refusée, runtime introuvable…
        raise AgentUnavailable(f"{type(exc).__name__} : {exc}") from exc
    finally:
        if http is not None:
            await http.aclose()


async def call_adk_rest(url: str, text: str, customer_id: str, timeout_s: float, federated: bool = False) -> dict:
    """Agent ADK déployé par `adk deploy agent_engine` (module 8.5) : serveur REST de l'ADK (sans route A2A),
    joint par l'API de base du runtime. Une session par appel."""
    started = time.perf_counter()
    try:
        if federated:     # multi-cloud : orchestrateur sur AWS, jeton obtenu par Workload Identity Federation
            from .federation import GcpFederatedAuth
            auth = GcpFederatedAuth()
        else:
            auth = GoogleAuth()
        async with httpx.AsyncClient(timeout=timeout_s, auth=auth) as http:
            app = (await http.get(f"{url}list-apps")).raise_for_status().json()[0]
            r = await http.post(f"{url}apps/{app}/users/{customer_id}/sessions", json={"customer_id": customer_id})
            session = r.raise_for_status().json()["id"]
            r = await http.post(f"{url}run", json={"app_name": app, "user_id": customer_id, "session_id": session,
                                                   "new_message": {"role": "user", "parts": [{"text": text}]}})
            events = r.raise_for_status().json()
    except Exception as exc:
        raise AgentUnavailable(f"{type(exc).__name__} : {safe_error(str(exc))}") from exc
    texts, calls, usage, model = [], [], {}, None
    for ev in events:
        for part in (ev.get("content") or {}).get("parts") or []:
            if part.get("text") and not part.get("thought"):
                texts.append(part["text"])
            if fc := part.get("functionCall"):
                calls.append({"name": fc.get("name"), "args": fc.get("args", {})})
            if (fr := part.get("functionResponse")) and calls:
                resp = dict(fr.get("response") or {})
                if "elapsed_ms" in resp:
                    calls[-1]["latency_ms"] = resp.pop("elapsed_ms")
                calls[-1]["output"] = _short(resp)
        if u := ev.get("usageMetadata"):
            usage = {"inputTokens": int(u.get("promptTokenCount") or 0),
                     "outputTokens": int(u.get("candidatesTokenCount") or 0)}
        model = (ev.get("customMetadata") or {}).get("model", model)
    return {"text": (texts[-1] if texts else "").strip(), "latency_ms": round((time.perf_counter() - started) * 1000),
            "tool_calls": calls, "usage": usage, "model": model, "steps": [], "chart_png_base64": None}
