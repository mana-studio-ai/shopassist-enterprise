"""Appels A2A sortants de l'orchestrateur (a2a-sdk 1.3, compatible avec les agents en protocole 0.3)."""
from __future__ import annotations

import time

import httpx
from a2a.client import ClientConfig, create_client
from a2a.helpers.proto_helpers import get_message_text, get_artifact_text, new_text_message
from a2a.types import Role, SendMessageRequest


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
        async for event in client.send_message(request):
            if event.HasField("message"):
                parts.append(get_message_text(event.message))
            elif event.HasField("task"):
                for artifact in event.task.artifacts:
                    parts.append(get_artifact_text(artifact))
                if not event.task.artifacts and event.task.status.HasField("message"):
                    parts.append(get_message_text(event.task.status.message))
        return {"text": "\n".join(p for p in parts if p).strip(),
                "latency_ms": round((time.perf_counter() - started) * 1000)}
    except Exception as exc:  # timeouts, 401/403, connexion refusée…
        raise AgentUnavailable(f"{url} : {exc}") from exc
    finally:
        await http.aclose()
