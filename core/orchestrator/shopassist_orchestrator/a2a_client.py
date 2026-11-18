"""Appels A2A sortants de l'orchestrateur (a2a-sdk 1.3, compatible avec les agents en protocole 0.3)."""
from __future__ import annotations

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
    if task.artifacts:
        return [get_artifact_text(a, delimiter="") for a in task.artifacts]
    if task.status.HasField("message"):
        return [get_message_text(task.status.message)]
    agent_msgs = [m for m in task.history if m.role == Role.ROLE_AGENT]
    return [get_message_text(agent_msgs[-1])] if agent_msgs else []


def task_data(task) -> dict:
    """Données structurées jointes par l'agent (artefact `tool_calls` : outils appelés, tokens, modèle)."""
    out: dict = {}
    for artifact in task.artifacts:
        for part in artifact.parts:
            if part.HasField("data"):
                value = MessageToDict(part.data)
                if isinstance(value, dict):
                    out.update(value)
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
