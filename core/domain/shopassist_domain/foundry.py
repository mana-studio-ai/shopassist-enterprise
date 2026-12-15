"""Modèles Foundry (Azure, module 6) appelés avec un jeton Entra, sans clé.

Dans un hosted agent, le jeton est celui de l'identité Entra de l'agent ; en local, celui de la session `az login`
(DefaultAzureCredential). Point d'accès : API OpenAI v1 de la ressource Foundry, déduite de FOUNDRY_PROJECT_ENDPOINT
(variable injectée par la plateforme dans chaque hosted agent).

Noms des déploiements : CHAT_MAIN_DEPLOYMENT / CHAT_SMALL_DEPLOYMENT. Le préfixe FOUNDRY_ est réservé dans azure.yaml ;
les anciens noms FOUNDRY_CHAT_MAIN / FOUNDRY_CHAT_SMALL restent lus en local (.env).
"""
from __future__ import annotations

import os
from urllib.parse import urlparse

COGNITIVE_SCOPE = "https://cognitiveservices.azure.com/.default"
SEARCH_SCOPE = "https://search.azure.com/.default"

_credential = None


def deployment(kind: str = "main") -> str:
    k = kind.upper()
    return os.getenv(f"CHAT_{k}_DEPLOYMENT") or os.getenv(f"FOUNDRY_CHAT_{k}") or f"chat-{kind}-eu"


def openai_base_url() -> str:
    """https://<ressource>.services.ai.azure.com/openai/v1 (ou AZURE_OPENAI_BASE_URL)."""
    if url := os.getenv("AZURE_OPENAI_BASE_URL"):
        return url.rstrip("/")
    host = urlparse(os.environ["FOUNDRY_PROJECT_ENDPOINT"]).netloc
    return f"https://{host}/openai/v1"


def token(scope: str = COGNITIVE_SCOPE) -> str:
    """Jeton Entra (mis en cache et renouvelé par azure-identity)."""
    global _credential
    if _credential is None:
        from azure.identity import DefaultAzureCredential
        _credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
    return _credential.get_token(scope).token


def entra_auth(auth_base, scope: str = COGNITIVE_SCOPE):
    """Authentification httpx (`entra_auth(httpx.Auth)()`) : en-tête Bearer renouvelé à chaque requête."""

    class EntraAuth(auth_base):
        def auth_flow(self, request):
            request.headers["Authorization"] = f"Bearer {token(scope)}"
            yield request

    return EntraAuth


class ContentFiltered(Exception):
    """Requête bloquée par le guardrail du déploiement (HTTP 400, code content_filter)."""

    def __init__(self, filters: list[str]):
        super().__init__("bloqué par le guardrail : " + ", ".join(filters))
        self.filters = filters


def blocked_filters(body: dict) -> list[str]:
    """Contrôles du guardrail déclenchés, d'après la réponse d'erreur content_filter."""
    result = body.get("error", {}).get("innererror", {}).get("content_filter_result", {})
    out = [k for k, v in result.items() if isinstance(v, dict) and v.get("filtered")]
    return out or ["content_filter"]


def chat(messages: list[dict], kind: str = "main", max_tokens: int = 800, timeout: float = 60, **params) -> dict:
    """Chat Completions (synchrone). Renvoie {text, model, usage}. Lève ContentFiltered si le guardrail bloque."""
    import httpx
    model = deployment(kind)
    r = httpx.post(f"{openai_base_url()}/chat/completions", timeout=timeout,
                   headers={"Authorization": f"Bearer {token()}"},
                   json={"model": model, "messages": messages, "max_completion_tokens": max_tokens, **params})
    if r.status_code == 400 and r.json().get("error", {}).get("code") == "content_filter":
        raise ContentFiltered(blocked_filters(r.json()))
    r.raise_for_status()
    body = r.json()
    usage = body.get("usage") or {}
    return {"text": (body["choices"][0]["message"].get("content") or "").strip(), "model": model,
            "usage": {"inputTokens": usage.get("prompt_tokens", 0), "outputTokens": usage.get("completion_tokens", 0)}}


def start_embedded_mcp() -> bool:
    """Module 6.4 : serveur MCP Commandes lancé dans le conteneur de l'agent (127.0.0.1:8100, non exposé).

    Activé par EMBEDDED_MCP=true, tant que le serveur MCP n'est pas déployé sur Container Apps derrière la toolbox
    (module 6.5). L'agent l'appelle à son adresse par défaut (TOOLS_GATEWAY_URL non défini)."""
    if os.getenv("EMBEDDED_MCP", "false").lower() != "true" or os.getenv("TOOLS_GATEWAY_URL"):
        return False                      # 6.5 : toolbox définie (TOOLS_GATEWAY_URL) -> plus de MCP embarqué
    import threading

    import uvicorn
    from orders_mcp.server import app

    server = uvicorn.Server(uvicorn.Config(app(), host="127.0.0.1", port=8100, log_level="warning"))
    threading.Thread(target=server.run, daemon=True, name="mcp-commandes").start()
    return True


# --- Toolbox Foundry (module 6.5) ---------------------------------------------------------------------------------
# Les agents Commandes et Remboursement appellent le serveur MCP Commandes à travers la toolbox du projet
# ({projet}/toolboxes/{nom}/mcp?api-version=v1, jeton Entra https://ai.azure.com). La toolbox ne relaie pas
# l'en-tête du client : le serveur MCP fait confiance à l'appelant authentifié, et c'est l'agent qui vérifie que
# l'outil vise bien le client de la conversation (lu dans le message A2A).
AI_SCOPE = "https://ai.azure.com/.default"
OWN_CUSTOMER_ONLY = "Accès refusé : je ne peux consulter que les commandes du compte du client connecté."
NO_CUSTOMER = "Identité du client absente : appel refusé."


def is_toolbox_url(url: str | None) -> bool:
    return bool(url) and "/toolboxes/" in url


def toolbox_tool(available: list[str], name: str) -> str:
    """Nom exposé par la toolbox (« {label}.{outil} ») pour un outil MCP, ou le nom tel quel."""
    if name in available:
        return name
    return next((t for t in available if t.endswith("." + name) or t.endswith("___" + name)), name)


def caller_check(args: dict, caller: str | None) -> str | None:
    """Message de refus si l'outil vise un autre client que celui de la conversation (None si l'appel est permis)."""
    if "customer_id" not in args:
        return None
    if not caller:
        return NO_CUSTOMER
    return None if args["customer_id"] == caller else OWN_CUSTOMER_ONLY
