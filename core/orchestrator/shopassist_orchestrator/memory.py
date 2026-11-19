"""Mémoire AgentCore de l'orchestrateur (module 4.7), active si AGENTCORE_MEMORY_ID est défini.

- Début de tour : `retrieve` cherche, pour ce client (actorId), les préférences et les faits extraits des conversations
  précédentes (stratégies User preferences et Semantic), et les joint à la question transmise à l'agent.
- Fin de tour : `store` enregistre la question et la réponse (événement de conversation) ; AgentCore en extrait
  ensuite, de façon asynchrone, les préférences, les faits et le résumé de la session.

Espaces de noms (créés par make aws-memory-create) : /customers/{actorId}/preferences, /customers/{actorId}/facts,
/customers/{actorId}/sessions/{sessionId}. Une erreur de mémoire ne bloque jamais la conversation.
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timezone

log = logging.getLogger(__name__)
NAMESPACES = {"preferences": "/customers/{actor}/preferences", "facts": "/customers/{actor}/facts"}
_SAFE_ID = re.compile(r"[^a-zA-Z0-9_-]")


def memory_id() -> str | None:
    return os.getenv("AGENTCORE_MEMORY_ID") or None


def _client():
    import boto3
    return boto3.client("bedrock-agentcore", region_name=os.getenv("AWS_REGION", "eu-central-1"))


def _id(value: str) -> str:
    return _SAFE_ID.sub("-", value)[:100] or "anonyme"


def summary(counts: dict[str, int]) -> str:
    """« 1 préférence, 0 fait » : résumé de la trace (le contenu des souvenirs n'y figure pas)."""
    p, f = counts.get("preferences", 0), counts.get("facts", 0)
    return f"{p} préférence{'s' if p > 1 else ''}, {f} fait{'s' if f > 1 else ''}"


def retrieve(customer_id: str, question: str, client=None, counts: dict | None = None) -> list[str]:
    """Préférences et faits connus du client, pertinents pour la question (3 au plus par espace de noms).

    counts reçoit le nombre de souvenirs retenus par espace de noms (preferences, facts), pour la trace.
    """
    mid = memory_id()
    if not mid:
        return []
    client = client or _client()
    found: list[str] = []
    for kind, template in NAMESPACES.items():
        r = client.retrieve_memory_records(memoryId=mid, namespace=template.format(actor=_id(customer_id)),
                                           searchCriteria={"searchQuery": question, "topK": 3}, maxResults=3)
        for rec in r.get("memoryRecordSummaries", []):
            text = (rec.get("content") or {}).get("text", "").strip()
            if text and text not in found:
                found.append(text)
                if counts is not None:
                    counts[kind] = counts.get(kind, 0) + 1
    return found


def store(customer_id: str, session_id: str, question: str, answer: str, client=None) -> bool:
    mid = memory_id()
    if not mid or not answer:
        return False
    client = client or _client()
    client.create_event(memoryId=mid, actorId=_id(customer_id), sessionId=_id(session_id),
                        eventTimestamp=datetime.now(timezone.utc),
                        payload=[{"conversational": {"role": "USER", "content": {"text": question}}},
                                 {"conversational": {"role": "ASSISTANT", "content": {"text": answer}}}])
    return True


def safe(fn, *args, default=None):
    """Appel mémoire sans jamais casser le tour : en cas d'erreur, on continue sans mémoire (et on le journalise)."""
    try:
        return fn(*args)
    except Exception as exc:
        log.warning("Mémoire AgentCore indisponible : %s", str(exc)[:300])
        return default
