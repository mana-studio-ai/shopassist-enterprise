"""Appels A2A sortants de l'orchestrateur (a2a-sdk 1.3, compatible avec les agents en protocole 0.3)."""
from __future__ import annotations

import json
import time

import httpx
from google.protobuf.json_format import MessageToDict
from a2a.client import ClientConfig, create_client
from a2a.helpers.proto_helpers import get_message_text, get_artifact_text, new_text_message
from a2a.types import Role, SendMessageRequest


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
    """L'agent n'a pas répondu (timeout, refus d'accès, panne)."""


async def call_agent(url: str, text: str, customer_id: str, timeout_s: float = 30.0) -> dict:
    """Envoie un message à un agent A2A et renvoie son texte, la latence et le protocole utilisé.

    En local, l'identité du client voyage dans l'en-tête x-customer-id. En cloud, elle est remplacée
    par un jeton délégué (AgentCore Identity, Entra, Workload Identity Federation).
    """
    started = time.perf_counter()
    http = httpx.AsyncClient(headers={"x-customer-id": customer_id}, timeout=timeout_s)
    try:
        client = await create_client(url, client_config=ClientConfig(httpx_client=http, streaming=False))
        request = SendMessageRequest(message=new_text_message(text, role=Role.ROLE_USER))
        parts: list[str] = []
        data: dict = {}
        async for event in client.send_message(request):
            if event.HasField("message"):
                parts.append(get_message_text(event.message))
            elif event.HasField("task"):
                parts.extend(task_text(event.task))
                data.update(task_data(event.task))
        return {"text": "\n".join(p for p in parts if p).strip(),
                "latency_ms": round((time.perf_counter() - started) * 1000),
                "tool_calls": data.get("tool_calls", []), "usage": data.get("usage", {}), "model": data.get("model")}
    except Exception as exc:  # timeouts, 401/403, connexion refusée…
        raise AgentUnavailable(f"{url} : {exc}") from exc
    finally:
        await http.aclose()
