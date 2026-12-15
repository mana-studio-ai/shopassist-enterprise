"""Preuve de la fédération sans clé (module 10.2) : identité AWS du runtime, puis identités obtenues chez Azure et Google.

Activé seulement si ALLOW_WHOAMI=true (désactivé en production). La réponse ne contient ni jeton ni numéro de compte.
"""
from __future__ import annotations

import os
import re

from . import federation

AI_SCOPE = "https://ai.azure.com/.default"


def _mask(text: str) -> str:
    return re.sub(r"\d{12}", "<compte>", text)


def report() -> dict:
    import boto3

    arn = boto3.client("sts", region_name=os.getenv("AWS_REGION", "eu-central-1")).get_caller_identity()["Arn"]
    out: dict = {"aws": _mask(arn)}
    try:
        c = federation.claims(federation.entra_token(AI_SCOPE))
        out["azure"] = {"application": c.get("app_displayname") or "shopassist-orchestrator",
                        "appid": c.get("appid"), "roles": c.get("roles", [])}
    except Exception as exc:               # identifiant fédéré absent, émetteur inconnu…
        out["azure"] = f"échec : {type(exc).__name__}"
    try:
        token = federation.gcp_token()
        r = federation.httpx.get("https://oauth2.googleapis.com/tokeninfo", params={"access_token": token}, timeout=10)
        info = r.json() if r.is_success else {}
        pool = os.environ["GCP_WIF_PROVIDER"].split("/workloadIdentityPools/")[1].split("/")[0]
        out["gcp"] = {"principal": f"pool {pool}, rôle {arn.split('/')[1] if '/' in arn else arn}",
                      "expires_in_s": int(info.get("expires_in", 0)) or None}
    except Exception as exc:
        out["gcp"] = f"échec : {type(exc).__name__}"
    out["cles_lues"] = 0
    return out
