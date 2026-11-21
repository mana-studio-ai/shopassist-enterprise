"""Modèles Gemini (Google Cloud, module 8) appelés sans clé, avec les identifiants par défaut de l'application.

Sur Agent Runtime ou Cloud Run, le jeton est celui du compte de service qui exécute le code ; en local, celui de
`gcloud auth application-default login`.

Point d'accès des modèles : GEMINI_LOCATION, « eu » par défaut. Les modèles Gemini 4 ne sont pas servis par les
points d'accès régionaux européens (europe-west1 répond 404, constaté le 21/11/2026) ; le point d'accès multirégional
« eu » (aiplatform.eu.rep.googleapis.com) les sert, avec un traitement qui reste dans l'Union européenne. Les
ressources (Agent Runtime, RAG Engine, Cloud Run) restent, elles, en europe-west1 (GOOGLE_CLOUD_LOCATION).

Les agents qui ne sont pas écrits avec l'ADK (Strands, Agent Framework) passent par l'API compatible OpenAI
d'Agent Platform : https://{région}-aiplatform.googleapis.com/v1/projects/{projet}/locations/{région}/endpoints/openapi
avec un modèle nommé « google/<modèle> ».

Modèles : GEMINI_MODEL_MAIN / GEMINI_MODEL_SMALL.
"""
from __future__ import annotations

import os

SCOPE = "https://www.googleapis.com/auth/cloud-platform"
_creds = None
_project = None


def location() -> str:
    """Emplacement des modèles (eu, global ou une région)."""
    return os.getenv("GEMINI_LOCATION", "eu")


def api_host(loc: str | None = None) -> str:
    loc = loc or location()
    if loc == "global":
        return "aiplatform.googleapis.com"
    if loc in ("eu", "us"):
        return f"aiplatform.{loc}.rep.googleapis.com"
    return f"{loc}-aiplatform.googleapis.com"


def model(kind: str = "main") -> str:
    default = {"main": "gemini-4-carbon", "small": "gemini-4-hydrogen"}[kind]
    return os.getenv(f"GEMINI_MODEL_{kind.upper()}", default)


def _credentials():
    global _creds, _project
    if _creds is None:
        import google.auth
        _creds, _project = google.auth.default(scopes=[SCOPE])
    return _creds


def project() -> str:
    _credentials()
    return os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCP_PROJECT") or _project


def token() -> str:
    """Jeton OAuth du compte de service (ou de la session ADC), renouvelé avant expiration."""
    import google.auth.transport.requests
    creds = _credentials()
    if not creds.valid:
        creds.refresh(google.auth.transport.requests.Request())
    return creds.token


async def async_token() -> str:
    import asyncio
    return await asyncio.to_thread(token)


def openai_base_url() -> str:
    loc = location()
    return f"https://{api_host(loc)}/v1/projects/{project()}/locations/{loc}/endpoints/openapi"


def openai_model(kind: str = "main") -> str:
    return f"google/{model(kind)}"


def chat(messages: list[dict], kind: str = "main", max_tokens: int = 800, timeout: float = 60, **params) -> dict:
    """Chat Completions (synchrone) par l'API compatible OpenAI. Renvoie {text, model, usage}."""
    import httpx
    r = httpx.post(f"{openai_base_url()}/chat/completions", timeout=timeout,
                   headers={"Authorization": f"Bearer {token()}"},
                   json={"model": openai_model(kind), "messages": messages, "max_tokens": max_tokens, **params})
    r.raise_for_status()
    body = r.json()
    usage = body.get("usage") or {}
    return {"text": (body["choices"][0]["message"].get("content") or "").strip(), "model": model(kind),
            "usage": {"inputTokens": usage.get("prompt_tokens", 0), "outputTokens": usage.get("completion_tokens", 0)}}


SKIP_SIGNATURE = "skip_thought_signature_validator"   # valeur documentée par Google pour un historique sans signature


def _with_signatures(body: dict) -> dict:
    """Ajoute une signature aux appels d'outils de l'historique qui n'en ont pas (clients OpenAI génériques)."""
    for message in body.get("messages") or []:
        if message.get("role") == "assistant":
            for call in message.get("tool_calls") or []:
                call.setdefault("extra_content", {}).setdefault("google", {}).setdefault("thought_signature", SKIP_SIGNATURE)
    return body


def openai_http_client():
    """Client HTTP (httpx) pour AsyncOpenAI : complète les thought_signature avant l'envoi à Gemini."""
    import json

    import httpx

    class SignatureTransport(httpx.AsyncBaseTransport):
        def __init__(self):
            self.inner = httpx.AsyncHTTPTransport()

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path.endswith("/chat/completions"):
                body = _with_signatures(json.loads(await request.aread()))
                content = json.dumps(body).encode()
                headers = {k: v for k, v in request.headers.items() if k.lower() != "content-length"}
                request = httpx.Request(request.method, request.url, headers=headers, content=content,
                                        extensions=request.extensions)
            return await self.inner.handle_async_request(request)

        async def aclose(self):
            await self.inner.aclose()

    class KeepOpenClient(httpx.AsyncClient):
        """Strands ouvre et ferme un client OpenAI à chaque appel : le client HTTP partagé reste ouvert."""

        async def aclose(self):
            return None

        async def __aexit__(self, *exc):
            return None

    return KeepOpenClient(transport=SignatureTransport(), timeout=httpx.Timeout(120.0))
