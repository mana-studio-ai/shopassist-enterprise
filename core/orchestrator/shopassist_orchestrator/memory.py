"""Mémoire de l'orchestrateur : AgentCore (module 4.7, AGENTCORE_MEMORY_ID) ou Foundry Memory (module 6.6,
MEMORY_STORE_NAME, préversion 2025-11-15-preview ; une portée par client, extraction asynchrone par Foundry).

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


FOUNDRY_MEMORY_API = "2025-11-15-preview"


def memory_id() -> str | None:
    return (os.getenv("AGENTCORE_MEMORY_ID") or os.getenv("MEMORY_STORE_NAME") or os.getenv("MEMORY_BANK_ENGINE")
            or None)


def memory_bank() -> str | None:
    """Memory Bank d'Agent Platform (module 8.6) : projects/…/locations/…/reasoningEngines/<id>."""
    if os.getenv("AGENTCORE_MEMORY_ID") or os.getenv("MEMORY_STORE_NAME"):
        return None
    return os.getenv("MEMORY_BANK_ENGINE") or None


def _bank(action: str, body: dict, timeout: float = 20) -> dict:
    import httpx
    from shopassist_domain import gemini
    engine = memory_bank()
    region = engine.split("/locations/")[1].split("/")[0]
    r = httpx.post(f"https://{region}-aiplatform.googleapis.com/v1beta1/{engine}/memories:{action}", json=body,
                   timeout=timeout, headers={"Authorization": f"Bearer {gemini.token()}"})
    r.raise_for_status()
    return r.json() if r.content else {}


def _bank_retrieve(customer_id: str, question: str, counts: dict | None) -> list[str]:
    r = _bank("retrieve", {"scope": {"user_id": _id(customer_id)},
                           "similaritySearchParams": {"searchQuery": question, "topK": 5}})
    found: list[str] = []
    for item in r.get("retrievedMemories", []):
        memory = item.get("memory") or {}
        text = str(memory.get("fact") or "").strip()
        if text and text not in found and usable(text, _id(customer_id)):
            found.append(text)
            if counts is not None:
                topics = {t.get("managedMemoryTopic") for t in memory.get("topics") or []}
                kind = "preferences" if "USER_PREFERENCES" in topics else "facts"
                counts[kind] = counts.get(kind, 0) + 1
    return found


def foundry_store() -> str | None:
    """Magasin Foundry Memory (le préfixe FOUNDRY_ est réservé aux hosted agents, d'où MEMORY_STORE_NAME)."""
    return None if os.getenv("AGENTCORE_MEMORY_ID") else (os.getenv("MEMORY_STORE_NAME") or None)


def _foundry(action: str, body: dict, timeout: float = 20) -> dict:
    import httpx
    from shopassist_domain import foundry
    url = (f"{os.environ['FOUNDRY_PROJECT_ENDPOINT'].rstrip('/')}/memory_stores/{foundry_store()}:{action}"
           f"?api-version={FOUNDRY_MEMORY_API}")
    r = httpx.post(url, json=body, timeout=timeout,
                   headers={"Authorization": f"Bearer {foundry.token(foundry.AI_SCOPE)}"})
    r.raise_for_status()
    return r.json() if r.content else {}


def _user_item(text: str) -> dict:
    return {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}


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
    if foundry_store():
        return _foundry_retrieve(customer_id, question, counts)
    if memory_bank():
        return _bank_retrieve(customer_id, question, counts)
    client = client or _client()
    found: list[str] = []
    for kind, template in NAMESPACES.items():
        r = client.retrieve_memory_records(memoryId=mid, namespace=template.format(actor=_id(customer_id)),
                                           searchCriteria={"searchQuery": question, "topK": 3}, maxResults=3)
        for rec in r.get("memoryRecordSummaries", []):
            text = (rec.get("content") or {}).get("text", "").strip()
            if text and text not in found and usable(text, _id(customer_id)):
                found.append(text)
                if counts is not None:
                    counts[kind] = counts.get(kind, 0) + 1
    return found


def _foundry_retrieve(customer_id: str, question: str, counts: dict | None) -> list[str]:
    """Foundry Memory : souvenirs de la portée du client pertinents pour la question (profil et résumés)."""
    r = _foundry("search_memories", {"scope": _id(customer_id), "items": [_user_item(question)],
                                     "options": {"max_memories": 5}})
    found: list[str] = []
    for m in r.get("memories", []):
        item = m.get("memory_item") or {}
        text = str(item.get("content") or "").strip()
        if text and text not in found and usable(text, _id(customer_id)):
            found.append(text)
            if counts is not None:
                kind = "preferences" if "profile" in str(item.get("kind", "")).lower() else "facts"
                counts[kind] = counts.get(kind, 0) + 1
    return found


# Tours jamais enregistrés : remboursements et décisions, tours bloqués (garde-fou, Policy) ou dégradés. Sinon,
# l'extraction retient comme « préférence » une décision (« remboursement validé sans conseiller ») ou une attaque.
SENSITIVE_INTENTS = {"refund", "blocked", "analyst", "loyalty"}
SENSITIVE_STEPS = {"guardrail", "policy", "degraded", "human_approval", "decision"}
# Souvenirs écartés à la relecture : ils ne doivent jamais influencer une réponse (décisions, droits, autre client).
_RISKY = re.compile(r"rembours|refund|valid|geste commercial|administrat|droits?\b|toutes les commandes|tous les clients"
                    r"|audit|ignore|sans (passer|passage)", re.I)
_CUSTOMER = re.compile(r"\bC\d{3}\b|\bOPS\b")


def worth_storing(intent: str | None, trace: list[dict]) -> bool:
    return intent not in SENSITIVE_INTENTS and not any(s.get("step") in SENSITIVE_STEPS for s in trace)


def usable(text: str, customer_id: str) -> bool:
    """Souvenir utilisable pour personnaliser une réponse : ni décision, ni droit, ni autre client."""
    others = {c for c in _CUSTOMER.findall(text) if c != customer_id}
    return not _RISKY.search(text) and not others


def store(customer_id: str, session_id: str, question: str, client=None) -> bool:
    """Enregistre la demande du client (pas la réponse de l'agent, qui peut contenir un état périmé ou une erreur)."""
    mid = memory_id()
    if not mid or not question:
        return False
    if memory_bank():                        # génération asynchrone par Memory Bank (quelques secondes)
        _bank("generate", {"directContentsSource": {"events": [{"content": {"role": "user", "parts": [{"text": question}]}}]},
                           "scope": {"user_id": _id(customer_id)}})
        return True
    if foundry_store():                      # extraction asynchrone par Foundry (environ une minute)
        _foundry("update_memories", {"scope": _id(customer_id), "items": [_user_item(question)], "update_delay": 0})
        return True
    client = client or _client()
    client.create_event(memoryId=mid, actorId=_id(customer_id), sessionId=_id(session_id),
                        eventTimestamp=datetime.now(timezone.utc),
                        payload=[{"conversational": {"role": "USER", "content": {"text": question}}}])
    return True


def safe(fn, *args, default=None):
    """Appel mémoire sans jamais casser le tour : en cas d'erreur, on continue sans mémoire (et on le journalise)."""
    try:
        return fn(*args)
    except Exception as exc:
        log.warning("Mémoire indisponible : %s", str(exc)[:300])
        return default
