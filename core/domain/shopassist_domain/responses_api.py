"""Protocole « responses » des hosted agents Foundry (playground du portail), réduit au texte.

Le playground envoie une requête au format OpenAI Responses (`input` en texte ou en liste de messages, `stream`
éventuel) sur POST /responses. On en tire la question, on la confie à l'agent, et on renvoie un objet `response`
(ou, en streaming, la suite d'événements SSE response.created … response.completed) avec un seul message texte.

Client de la conversation : en-tête x-client-customer-id s'il est transmis, sinon PLAYGROUND_CUSTOMER_ID (client de
démonstration, à ne définir que pour le playground d'un projet de formation).
"""
from __future__ import annotations

import json
import os
import time
import uuid

CUSTOMER_HEADER = "x-client-customer-id"


def input_text(body: dict) -> str:
    """Dernier message utilisateur d'une requête Responses (texte brut ou liste d'éléments)."""
    data = body.get("input")
    if isinstance(data, str):
        return data
    texts: list[str] = []
    for item in data or []:
        if not isinstance(item, dict) or item.get("role", "user") != "user":
            continue
        content = item.get("content")
        if isinstance(content, str):
            texts = [content]
        elif isinstance(content, list):
            texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") in ("input_text", "text")]
    return "\n".join(t for t in texts if t).strip()


def conversation_id(body: dict) -> str | None:
    conv = body.get("conversation")
    if isinstance(conv, dict):
        conv = conv.get("id")
    return conv or body.get("previous_response_id")


def customer(headers: dict[str, str]) -> str | None:
    return headers.get(CUSTOMER_HEADER) or os.getenv("PLAYGROUND_CUSTOMER_ID") or None


def response_object(text: str, body: dict, status: str = "completed") -> dict:
    rid, mid = f"resp_{uuid.uuid4().hex}", f"msg_{uuid.uuid4().hex}"
    out = {"id": rid, "object": "response", "created_at": int(time.time()), "status": status,
           "model": body.get("model") or "shopassist", "output": [{
               "type": "message", "id": mid, "status": "completed", "role": "assistant",
               "content": [{"type": "output_text", "text": text, "annotations": []}]}],
           "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}}
    if conv := body.get("conversation"):
        out["conversation"] = conv if isinstance(conv, dict) else {"id": conv}
    return out


def sse_events(obj: dict) -> bytes:
    """Événements SSE d'une réponse déjà complète (un seul delta de texte)."""
    msg = obj["output"][0]
    text = msg["content"][0]["text"]
    pending = {**obj, "status": "in_progress", "output": []}
    item = {**msg, "status": "in_progress", "content": []}
    part = {"type": "output_text", "text": "", "annotations": []}
    events = [
        ("response.created", {"response": pending}),
        ("response.in_progress", {"response": pending}),
        ("response.output_item.added", {"output_index": 0, "item": item}),
        ("response.content_part.added", {"item_id": msg["id"], "output_index": 0, "content_index": 0, "part": part}),
        ("response.output_text.delta", {"item_id": msg["id"], "output_index": 0, "content_index": 0, "delta": text}),
        ("response.output_text.done", {"item_id": msg["id"], "output_index": 0, "content_index": 0, "text": text}),
        ("response.content_part.done", {"item_id": msg["id"], "output_index": 0, "content_index": 0,
                                        "part": msg["content"][0]}),
        ("response.output_item.done", {"output_index": 0, "item": msg}),
        ("response.completed", {"response": obj}),
    ]
    return b"".join(f"event: {name}\ndata: {json.dumps({'type': name, 'sequence_number': i, **data}, ensure_ascii=False)}\n\n".encode()
                    for i, (name, data) in enumerate(events))


def reply(text: str, body: dict) -> tuple[int, str, bytes]:
    """(statut, type de contenu, corps) d'une réponse Responses, en JSON ou en SSE selon `stream`."""
    obj = response_object(text, body)
    if body.get("stream"):
        return 200, "text/event-stream", sse_events(obj)
    return 200, "application/json", json.dumps(obj, ensure_ascii=False).encode()


def error(message: str, status: int = 400) -> tuple[int, str, bytes]:
    return status, "application/json", json.dumps({"error": {"message": message, "type": "invalid_request_error"}},
                                                  ensure_ascii=False).encode()


def a2a_text(result: dict) -> str:
    """Texte d'un résultat SendMessage A2A 1.0 ({"task": …} ou {"message": …})."""
    def texts(parts):
        return [p["text"] for p in parts or [] if isinstance(p, dict) and p.get("text")]
    task, msg = result.get("task") or {}, result.get("message")
    found = [t for a in task.get("artifacts", []) for t in texts(a.get("parts"))]
    if not found and (task.get("status") or {}).get("message"):
        found = texts(task["status"]["message"].get("parts"))
    if not found:
        agent_msgs = [m for m in task.get("history", []) if m.get("role") == "ROLE_AGENT"]
        found = texts((msg or (agent_msgs[-1] if agent_msgs else {})).get("parts"))
    return "\n".join(found)
