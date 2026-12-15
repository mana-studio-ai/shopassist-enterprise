"""Premier appel à Gemini en Europe (module 8.2) : uv run scripts/gcp_hello.py

Les modèles Gemini 4 sont servis par le point d'accès multirégional « eu » (traitement dans l'Union européenne),
pas par les points d'accès régionaux comme europe-west1. GEMINI_LOCATION=global pour comparer.
"""
# /// script
# dependencies = ["google-genai>=2.30"]
# ///
import os
import time
import warnings

from google import genai
from google.genai import types

warnings.filterwarnings("ignore", message="Your application has authenticated")
loc = os.getenv("GEMINI_LOCATION", "eu")
host = {"global": "aiplatform.googleapis.com", "eu": "aiplatform.eu.rep.googleapis.com"}.get(loc, f"{loc}-aiplatform.googleapis.com")
client = genai.Client(vertexai=True, project=os.environ["GOOGLE_CLOUD_PROJECT"], location=loc,
                      http_options=types.HttpOptions(base_url=f"https://{host}/"))
print(f"Point d'accès : {host} (emplacement {loc})")
for model in (os.getenv("GEMINI_MODEL_MAIN", "gemini-4-carbon"), os.getenv("GEMINI_MODEL_SMALL", "gemini-4-hydrogen")):
    for attempt in range(6):          # quota partagé (niveau 0) : un 429 passager se rejoue
        try:
            r = client.models.generate_content(model=model, contents="Réponds seulement : OK",
                                               config=types.GenerateContentConfig(max_output_tokens=200))
            break
        except genai.errors.ClientError as e:
            if e.code != 429 or attempt == 5:
                raise
            time.sleep(5 * (attempt + 1))
    u = r.usage_metadata
    print(f"{model:<20} {(r.text or '').strip():<4} jetons entrée={u.prompt_token_count} sortie={u.candidates_token_count}")
