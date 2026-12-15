"""Accès à l'API d'un backend : HTTP si une URL est configurée, sinon pile locale + API en processus."""
from __future__ import annotations

import contextlib
import os
import sys
import tempfile
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).parents[1]


def auth_headers(backend: str, customer: str) -> dict:
    """Module 5.1 : sur AWS, orchestrateur en JWT -> jeton Cognito du client de démo (C001 = sarah…), sinon rien."""
    if backend != "aws":
        return {}
    sys.path.insert(0, str(ROOT / "scripts" / "aws"))
    from cognito_users import token_for_customer
    token = token_for_customer(customer)
    return {"Authorization": f"Bearer {token}"} if token else {}


@contextlib.contextmanager
def api_session(backend: str):
    url = os.getenv("API_URL") or yaml.safe_load((ROOT / "config" / "backends.yaml").read_text())[backend]["api_url"]
    if not url and backend == "aws":            # version manuelle du module 4 : URL écrite par make aws-api-create
        state = ROOT / ".aws-manual.env"
        if state.exists():
            url = next((l.split("=", 1)[1] for l in state.read_text().splitlines() if l.startswith("API_URL=")), "")
    headers = {"Authorization": f"Bearer {os.environ['TEST_TOKEN']}"} if os.getenv("TEST_TOKEN") else {}
    if url:
        # API_TIMEOUT : recette juste après un déploiement, les runtimes démarrent à froid (module 15.2)
        with httpx.Client(base_url=url, timeout=float(os.getenv("API_TIMEOUT", "60")), headers=headers) as c:
            yield c
        return
    if backend != "local":
        raise SystemExit(f"Aucune URL d'API pour le backend {backend} : lancez make backends-refresh")
    # Backend local : la pile Docker (docker compose up) si son API répond, sinon une pile en processus.
    local = f"http://localhost:{os.getenv('API_PORT', '8080')}"
    try:
        up = httpx.get(local + "/health", timeout=1).status_code == 200
    except httpx.HTTPError:
        up = False
    if up:
        print(f"Backend local : API sur {local}\n", flush=True)
        with httpx.Client(base_url=local, timeout=120, headers=headers) as c:
            yield c
        return
    print("Backend local : pile démarrée en processus (modèles de LLM_PROVIDER, factices par défaut)\n", flush=True)
    sys.path.insert(0, str(ROOT / "scripts"))
    import devstack
    catalog = Path(tempfile.mkdtemp()) / "agents.yaml"
    procs = devstack.start(catalog)
    os.environ["AGENTS_CATALOG"] = str(catalog)
    from fastapi.testclient import TestClient
    from shopassist_api.main import app
    try:
        with TestClient(app) as c:
            yield c
    finally:
        devstack.stop(procs)
