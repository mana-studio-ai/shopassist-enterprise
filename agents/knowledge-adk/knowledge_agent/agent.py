"""Agent Connaissance : Google ADK. Répond sur les politiques et le catalogue, avec citation des sources.

Recherche (`search_knowledge`) selon KNOWLEDGE_BACKEND :
- `local` (défaut) : base documentaire du dépôt (docs/knowledge), copiée dans l'image ;
- `bedrock-kb` : Bedrock Knowledge Bases (API Retrieve, KNOWLEDGE_BASE_ID), module 4 ;
- `foundry-iq` : base Foundry IQ sur Azure AI Search (SEARCH_ENDPOINT, KNOWLEDGE_BASE_NAME), module 6, jeton Entra ;
- `rag-engine` : corpus RAG Engine d'Agent Platform (RAG_CORPUS, nom complet de la ressource), module 8.
"""
from __future__ import annotations

import os
import re
import time
import unicodedata
from pathlib import Path
from typing import AsyncGenerator

from google.adk.agents import LlmAgent
from google.adk.models import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

DOCS_DIR = Path(os.getenv("KNOWLEDGE_DIR", Path(__file__).parents[3] / "docs" / "knowledge"))
_STOP = {"le", "la", "les", "un", "une", "des", "de", "du", "et", "a", "pour", "est", "quelle", "quel",
         "combien", "je", "j", "ai", "mon", "ma", "mes", "en", "d", "l", "y", "il", "vous", "votre", "client",
         "sur", "dans", "pas", "que", "qui", "avec", "par", "plus", "jours", "jour", "faire", "peux", "puis"}


def _norm(text: str) -> list[str]:
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    # Racinisation simple : les 6 premières lettres (« retourner » et « retour » se rejoignent).
    return [w[:6] for w in re.findall(r"[a-z0-9]+", text) if w not in _STOP and len(w) > 2]


def _sections() -> list[tuple[str, str, str]]:
    out = []
    for path in sorted(DOCS_DIR.glob("*.md")):
        title, current = path.stem, []
        for line in path.read_text(encoding="utf-8").splitlines() + ["## "]:
            if line.startswith("#"):
                if current:
                    out.append((path.name, title, " ".join(current)))
                title, current = line.lstrip("# ").strip(), []
            elif line.strip():
                current.append(line.strip())
    return out


def search_bedrock_kb(query: str, client=None) -> list[dict]:
    """Recherche dans la Knowledge Base Bedrock : les 3 meilleurs extraits, avec le nom du document source."""
    if client is None:
        import boto3
        client = boto3.client("bedrock-agent-runtime", region_name=os.getenv("AWS_REGION", "eu-central-1"))
    r = client.retrieve(knowledgeBaseId=os.environ["KNOWLEDGE_BASE_ID"], retrievalQuery={"text": query},
                        retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": 3}})
    out = []
    for item in r.get("retrievalResults", []):
        location = item.get("location", {})
        uri = (location.get("s3Location") or {}).get("uri") or location.get("type", "kb")
        out.append({"source": uri.rsplit("/", 1)[-1], "section": "", "text": item.get("content", {}).get("text", ""),
                    "score": round(float(item.get("score", 0)), 3)})
    return out


SEARCH_API = "2026-10-01"   # API Azure AI Search GA (bases de connaissances Foundry IQ)


def search_foundry_iq(query: str, post=None) -> list[dict]:
    """Recherche dans la base Foundry IQ (effort minimal, extraits) : les 3 meilleurs documents, avec leur source."""
    import json
    if post is None:
        import httpx
        from shopassist_domain import foundry

        def post(url, body):
            r = httpx.post(url, json=body, timeout=30,
                           headers={"Authorization": f"Bearer {foundry.token(foundry.SEARCH_SCOPE)}"})
            r.raise_for_status()
            return r.json()
    kb = os.getenv("KNOWLEDGE_BASE_NAME", "shopassist-kb")
    res = post(f"{os.environ['SEARCH_ENDPOINT'].rstrip('/')}/knowledgebases('{kb}')/retrieve?api-version={SEARCH_API}",
               {"intents": [{"type": "semantic", "search": query}], "retrievalReasoningEffort": {"kind": "minimal"},
                "maxOutputDocuments": 3})
    refs = {str(r.get("id")): r for r in res.get("references", [])}
    out = []
    for msg in res.get("response", []):
        for content in msg.get("content", []):
            for item in json.loads(content.get("text") or "[]"):
                ref = refs.get(str(item.get("ref_id")), {})
                out.append({"source": f"{ref.get('docKey', item.get('title', 'kb'))}.md", "section": item.get("title", ""),
                            "text": item.get("content", ""), "score": round(float(ref.get("rerankerScore") or 0), 3)})
    return out[:3]


def _gcp_token() -> str:
    """Jeton OAuth du compte de service (Agent Runtime) ou des ADC du poste."""
    import google.auth
    from google.auth.transport.requests import Request
    global _CREDS
    if _CREDS is None:
        _CREDS, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    if not _CREDS.valid:
        _CREDS.refresh(Request())
    return _CREDS.token


_CREDS = None


def search_rag_engine(query: str, post=None) -> list[dict]:
    """Recherche dans le corpus RAG Engine (API retrieveContexts) : les 3 meilleurs extraits, avec leur fichier source."""
    corpus = os.environ["RAG_CORPUS"]          # projects/<p>/locations/<région>/ragCorpora/<id>
    parent = corpus.split("/ragCorpora/")[0]
    region = parent.rsplit("/", 1)[-1]
    if post is None:
        import httpx

        def post(url, body):
            r = httpx.post(url, json=body, timeout=30, headers={"Authorization": f"Bearer {_gcp_token()}"})
            r.raise_for_status()
            return r.json()
    res = post(f"https://{region}-aiplatform.googleapis.com/v1/{parent}:retrieveContexts",
               {"vertex_rag_store": {"rag_resources": [{"rag_corpus": corpus}]},
                "query": {"text": query, "rag_retrieval_config": {"top_k": 3}}})
    out = []
    for c in res.get("contexts", {}).get("contexts", []):
        src = c.get("sourceDisplayName") or c.get("sourceUri", "kb").rsplit("/", 1)[-1]
        out.append({"source": src, "section": "", "text": c.get("text", ""), "score": round(float(c.get("score", 0)), 3)})
    return out


def search_knowledge(query: str) -> dict:
    """Recherche dans les politiques de la boutique et les fiches produits. Renvoie les extraits avec leur source."""
    started = time.perf_counter()
    if os.getenv("KNOWLEDGE_BACKEND", "local") == "bedrock-kb":
        return {"results": search_bedrock_kb(query), "backend": "bedrock-kb",
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}
    if os.getenv("KNOWLEDGE_BACKEND", "local") == "rag-engine":
        return {"results": search_rag_engine(query), "backend": "rag-engine",
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}
    if os.getenv("KNOWLEDGE_BACKEND", "local") == "foundry-iq":
        return {"results": search_foundry_iq(query), "backend": "foundry-iq",
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}
    terms = set(_norm(query))
    scored = []
    for source, title, text in _sections():
        words = _norm(title + " " + text)
        score = sum(words.count(t) for t in terms) + 2 * sum(t in _norm(title) for t in terms)
        if score:
            scored.append((score, source, title, text))
    scored.sort(reverse=True)
    # elapsed_ms : durée de la recherche, reprise dans la trace de l'orchestrateur (panneau Traces).
    return {"results": [{"source": s, "section": t, "text": x} for _, s, t, x in scored[:3]],
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}


class FakeKnowledgeLlm(BaseLlm):
    """Modèle factice (LLM_PROVIDER=fake) : appelle search_knowledge puis répond en citant les sources."""

    model: str = "fake-knowledge"

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False
                                     ) -> AsyncGenerator[LlmResponse, None]:
        last = llm_request.contents[-1]
        responses = [p.function_response for p in last.parts or [] if p.function_response]
        if responses:
            results = responses[0].response.get("results", [])
            if not results:
                text = "Je n'ai pas trouvé cette information dans nos politiques. Un conseiller peut vous aider."
            else:
                text = " ".join(f"{r['text']} [source : {r['source']}]" for r in results[:2])
            yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))
            return
        question = " ".join(p.text for p in last.parts or [] if p.text)
        call = types.FunctionCall(name="search_knowledge", args={"query": question})
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(function_call=call)]))


def gemini_model(name: str):
    """Gemini via Agent Platform. GEMINI_LOCATION=eu : point d'accès multirégional européen
    (aiplatform.eu.rep.googleapis.com), les modèles Gemini 4 n'étant pas proposés dans europe-west1 (nov. 2026)."""
    location = os.getenv("GEMINI_LOCATION", "eu")
    if location != "eu":
        return name
    from functools import cached_property
    from google import genai
    from google.adk.models.google_llm import Gemini

    class EuGemini(Gemini):
        @cached_property
        def api_client(self) -> genai.Client:
            return genai.Client(vertexai=True, location="eu",
                                project=os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCP_PROJECT"),
                                http_options=types.HttpOptions(base_url="https://aiplatform.eu.rep.googleapis.com/",
                                                                retry_options=types.HttpRetryOptions(attempts=5)))

    return EuGemini(model=name)


def get_model():
    provider = os.getenv("LLM_PROVIDER", "fake")
    if provider == "fake":
        return FakeKnowledgeLlm()
    if provider == "gemini":
        return gemini_model(os.getenv("GEMINI_MODEL_MAIN", "gemini-2.5-pro"))
    if provider == "bedrock":
        # L'ADK passe par LiteLLM pour les modèles hors Gemini (API Converse de Bedrock, identifiants AWS du poste).
        from google.adk.models.lite_llm import LiteLlm
        from shopassist_domain.agentcore import guardrail_config
        guard = guardrail_config()      # garde-fou du module 4.6, transmis par LiteLLM à l'API Converse
        return LiteLlm(model=f"bedrock/converse/{os.getenv('BEDROCK_MODEL_MAIN', 'eu.amazon.nova-2-lite-v1:0')}",
                       aws_region_name=os.getenv("AWS_REGION", "eu-central-1"),
                       **({"guardrailConfig": guard} if guard else {}))
    if provider == "foundry":
        # Module 6.4 : déploiement Foundry via LiteLLM, jeton Entra de l'identité de l'agent (renouvelé par appel).
        from google.adk.models.lite_llm import LiteLlm
        from shopassist_domain import foundry
        return LiteLlm(model=f"azure/{foundry.deployment('main')}",
                       api_base=foundry.openai_base_url().removesuffix("/openai/v1"),
                       api_version="2025-04-01-preview", azure_ad_token_provider=foundry.token)
    raise ValueError(f"LLM_PROVIDER non géré par l'agent Connaissance : {provider}")


def model_name() -> str:
    provider = os.getenv("LLM_PROVIDER", "fake")
    if provider == "bedrock":
        return os.getenv("BEDROCK_MODEL_MAIN", "eu.amazon.nova-2-lite-v1:0")
    if provider == "gemini":
        return os.getenv("GEMINI_MODEL_MAIN", "gemini-2.5-pro")
    if provider == "foundry":
        from shopassist_domain import foundry
        return foundry.deployment("main")
    return "fake-knowledge"


def count_tokens(callback_context, llm_response: LlmResponse):
    """Cumule les tokens de tous les appels au modèle du tour (l'A2A ne publie que ceux du dernier) et ajoute le modèle."""
    total = callback_context.state.get("temp:tokens", {"prompt": 0, "candidates": 0})
    u = llm_response.usage_metadata
    if u is not None:
        total = {"prompt": total["prompt"] + (u.prompt_token_count or 0),
                 "candidates": total["candidates"] + (u.candidates_token_count or 0)}
        callback_context.state["temp:tokens"] = total
        llm_response.usage_metadata = types.GenerateContentResponseUsageMetadata(
            prompt_token_count=total["prompt"], candidates_token_count=total["candidates"],
            total_token_count=total["prompt"] + total["candidates"])
    llm_response.custom_metadata = {**(llm_response.custom_metadata or {}), "model": model_name()}
    return None


root_agent = LlmAgent(
    name="knowledge",
    description="Répond sur les politiques de la boutique (retours, livraison, garantie) et le catalogue, avec sources.",
    model=get_model(),
    instruction=("Tu es l'agent Connaissance de ShopAssist. Appelle toujours search_knowledge, réponds uniquement "
                 "à partir des extraits trouvés et cite leur source. Si rien n'est trouvé, dis-le."),
    tools=[search_knowledge],
    after_model_callback=count_tokens,
)
