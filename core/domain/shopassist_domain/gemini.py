"""Modèles Gemini (Google Cloud, module 8) appelés sans clé, avec les identifiants par défaut de l'application.

Sur Agent Runtime ou Cloud Run, le jeton est celui du compte de service qui exécute le code ; en local, celui de
`gcloud auth application-default login`. Les appels restent dans la région GOOGLE_CLOUD_LOCATION (europe-west1 par
défaut) : point d'accès régional, jamais le point d'accès global.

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
    return os.getenv("GOOGLE_CLOUD_LOCATION") or os.getenv("GCP_REGION") or "europe-west1"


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
    return f"https://{loc}-aiplatform.googleapis.com/v1/projects/{project()}/locations/{loc}/endpoints/openapi"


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
