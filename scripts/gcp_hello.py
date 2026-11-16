"""Premier appel régional à Gemini (module 8.2) : uv run scripts/gcp_hello.py

Les requêtes restent dans la région europe-west1 (pas de point de terminaison global).
"""
# /// script
# dependencies = ["google-genai>=2.30"]
# ///
import os

from google import genai

client = genai.Client(vertexai=True, project=os.environ["GOOGLE_CLOUD_PROJECT"], location="europe-west1")
for model in (os.getenv("GEMINI_MODEL_MAIN", "gemini-2.5-pro"), os.getenv("GEMINI_MODEL_SMALL", "gemini-2.5-flash")):
    r = client.models.generate_content(model=model, contents="Réponds seulement : OK")
    u = r.usage_metadata
    print(f"{model:<22} {r.text.strip():<4} tokens entrée={u.prompt_token_count} sortie={u.candidates_token_count}")
