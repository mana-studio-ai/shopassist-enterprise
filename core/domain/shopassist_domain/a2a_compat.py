"""Traduction A2A 1.0 -> 0.3 pour un serveur A2A 0.3 (agent Commandes, Strands 1.65 / a2a-sdk 0.3).

Les hosted agents Foundry n'acceptent que la déclaration « a2a 1.0.0 » : la passerelle relaie alors au conteneur les
méthodes JSON-RPC de la version 1.0 (SendMessage, GetTask, CancelTask), que a2a-sdk 0.3 ne connaît pas. Ce middleware
traduit la requête en 0.3 (message/send, tasks/get, tasks/cancel) et la réponse en 1.0. Les requêtes 0.3 (AgentCore,
orchestrateur local) passent sans modification. Seul l'envoi non diffusé (non streaming) est pris en charge.
"""
from __future__ import annotations

import json

METHODS_10_TO_03 = {"SendMessage": "message/send", "GetTask": "tasks/get", "CancelTask": "tasks/cancel"}
ROLES_10_TO_03 = {"ROLE_USER": "user", "ROLE_AGENT": "agent"}
ROLES_03_TO_10 = {v: k for k, v in ROLES_10_TO_03.items()}


def _state_10(state: str) -> str:
    return "TASK_STATE_" + (state or "unspecified").upper().replace("-", "_")


def part_to_03(part: dict) -> dict:
    meta = {"metadata": part["metadata"]} if part.get("metadata") else {}
    if "text" in part:
        return {"kind": "text", "text": part["text"], **meta}
    if "data" in part:
        return {"kind": "data", "data": part["data"], **meta}
    file = {k3: part[k1] for k1, k3 in (("filename", "name"), ("mediaType", "mimeType")) if part.get(k1)}
    if part.get("url"):
        file["uri"] = part["url"]
    elif part.get("raw"):
        file["bytes"] = part["raw"]
    return {"kind": "file", "file": file, **meta}


def part_to_10(part: dict) -> dict:
    meta = {"metadata": part["metadata"]} if part.get("metadata") else {}
    kind = part.get("kind")
    if kind == "text":
        return {"text": part.get("text", ""), **meta}
    if kind == "data":
        return {"data": part.get("data"), **meta}
    file = part.get("file") or {}
    out = {k10: file[k3] for k3, k10 in (("name", "filename"), ("mimeType", "mediaType")) if file.get(k3)}
    out.update({"url": file["uri"]} if file.get("uri") else {"raw": file.get("bytes", "")})
    return {**out, **meta}


def message_to_03(msg: dict) -> dict:
    out = {k: v for k, v in msg.items() if k not in ("role", "parts")}
    return {**out, "kind": "message", "role": ROLES_10_TO_03.get(msg.get("role"), "user"),
            "parts": [part_to_03(p) for p in msg.get("parts", [])]}


def message_to_10(msg: dict) -> dict:
    out = {k: v for k, v in msg.items() if k not in ("kind", "role", "parts")}
    return {**out, "role": ROLES_03_TO_10.get(msg.get("role"), "ROLE_AGENT"),
            "parts": [part_to_10(p) for p in msg.get("parts", [])]}


def task_to_10(task: dict) -> dict:
    out = {k: v for k, v in task.items() if k not in ("kind", "status", "artifacts", "history")}
    status = dict(task.get("status") or {})
    status["state"] = _state_10(status.get("state"))
    if status.get("message"):
        status["message"] = message_to_10(status["message"])
    out["status"] = status
    if task.get("artifacts"):
        out["artifacts"] = [{**{k: v for k, v in a.items() if k != "parts"},
                             "parts": [part_to_10(p) for p in a.get("parts", [])]} for a in task["artifacts"]]
    if task.get("history"):
        out["history"] = [message_to_10(m) for m in task["history"]]
    return out


def request_to_03(rpc: dict) -> dict:
    method, params = rpc["method"], dict(rpc.get("params") or {})
    if method == "SendMessage":
        params["message"] = message_to_03(params.get("message") or {})
        params["configuration"] = {"blocking": True, **{k: v for k, v in (params.get("configuration") or {}).items()
                                                        if k in ("acceptedOutputModes", "historyLength")}}
    elif method in ("GetTask", "CancelTask"):
        params = {k: v for k, v in params.items() if k in ("id", "historyLength", "metadata")}
        if "name" in rpc.get("params", {}) and "id" not in params:     # forme « tasks/<id> »
            params["id"] = rpc["params"]["name"].rsplit("/", 1)[-1]
    return {**rpc, "method": METHODS_10_TO_03[method], "params": params}


def response_to_10(method: str, rpc: dict) -> dict:
    if "result" not in rpc:
        return rpc                       # erreur JSON-RPC : même forme dans les deux versions
    result = rpc["result"] or {}
    if method == "SendMessage":
        result = {"message": message_to_10(result)} if result.get("kind") == "message" else {"task": task_to_10(result)}
    else:
        result = task_to_10(result)
    return {**rpc, "result": result}


class A2A10CompatMiddleware:
    """Accepte les méthodes A2A 1.0 devant un serveur A2A 0.3 (requête et réponse traduites)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST":
            return await self.app(scope, receive, send)
        body = await read_body(receive)
        try:
            rpc = json.loads(body)
        except ValueError:
            rpc = None
        method = rpc.get("method") if isinstance(rpc, dict) else None
        if method not in METHODS_10_TO_03:
            return await self.app(scope, _replay(body), send)

        new_body = json.dumps(request_to_03(rpc)).encode()
        headers = [(k, v) for k, v in scope.get("headers", []) if k.lower() not in (b"content-length", b"a2a-version")]
        headers.append((b"content-length", str(len(new_body)).encode()))
        start, parts = {}, []

        async def capture(message):
            if message["type"] == "http.response.start":
                start.update(message)
            elif message["type"] == "http.response.body":
                parts.append(message.get("body", b""))
                if not message.get("more_body"):
                    out = b"".join(parts)
                    try:
                        out = json.dumps(response_to_10(method, json.loads(out)), ensure_ascii=False).encode()
                    except ValueError:
                        pass
                    hdrs = [(k, v) for k, v in start.get("headers", []) if k.lower() != b"content-length"]
                    await send({**start, "headers": [*hdrs, (b"content-length", str(len(out)).encode())]})
                    await send({"type": "http.response.body", "body": out})

        return await self.app({**scope, "headers": headers}, _replay(new_body), capture)


async def read_body(receive) -> bytes:
    chunks, more = [], True
    while more:
        message = await receive()
        chunks.append(message.get("body", b""))
        more = message.get("more_body", False)
    return b"".join(chunks)


def customer_from_metadata(body: bytes) -> str | None:
    """Client porté par les métadonnées d'un message A2A (params.message.metadata ou params.metadata).

    Hosted agents Foundry : la passerelle A2A ne relaie aucun en-tête x-client-*, l'appelant (orchestrateur, make
    azure-agent-ask) place donc customer_id dans les métadonnées. Il est authentifié par Entra (rôle sur le projet).
    """
    try:
        params = json.loads(body).get("params") or {}
    except (ValueError, AttributeError):
        return None
    for meta in ((params.get("message") or {}).get("metadata"), params.get("metadata")):
        if isinstance(meta, dict) and isinstance(meta.get("customer_id"), str):
            return meta["customer_id"]
    return None


def _replay(body: bytes):
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}
    return receive
