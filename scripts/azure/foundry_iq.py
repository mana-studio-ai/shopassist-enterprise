"""Crée (ou met à jour) la base de connaissances Foundry IQ sur Azure AI Search : source Blob + knowledge base.

Appelé par le module Terraform azure/search. Authentification : jeton Entra de la session az (aucune clé).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import urllib.request

API = "2025-11-01-preview"   # version figée dans versions.md


def token() -> str:
    return subprocess.check_output(["az", "account", "get-access-token", "--resource", "https://search.azure.com",
                                    "--query", "accessToken", "-o", "tsv"], text=True).strip()


def put(url: str, body: dict, tok: str) -> None:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="PUT",
                                 headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        print(r.status, url.split("?")[0])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--search", required=True)
    ap.add_argument("--storage", required=True, help="ID ARM du compte de stockage")
    ap.add_argument("--container", default="knowledge")
    ap.add_argument("--kb", default="shopassist-kb")
    a = ap.parse_args()
    base, tok = f"https://{a.search}.search.windows.net", token()
    put(f"{base}/knowledgesources/{a.kb}-blob?api-version={API}", {
        "name": f"{a.kb}-blob", "kind": "azureBlob",
        "azureBlobParameters": {"connectionString": f"ResourceId={a.storage};", "containerName": a.container},
    }, tok)
    put(f"{base}/knowledgebases/{a.kb}?api-version={API}", {
        "name": a.kb, "knowledgeSources": [{"name": f"{a.kb}-blob"}], "outputMode": "extractiveData",
    }, tok)


if __name__ == "__main__":
    main()
