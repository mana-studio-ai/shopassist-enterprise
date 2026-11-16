"""Preuve de la fédération sans clé (module 10.2) : identité AWS du runtime, puis identités obtenues chez Azure et Google.

Activé seulement si ALLOW_WHOAMI=true (désactivé en production).
"""
from __future__ import annotations

import base64
import json
import os

import httpx


def _claims(jwt: str) -> dict:
    part = jwt.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def report() -> dict:
    import boto3

    out: dict = {"aws": boto3.client("sts").get_caller_identity()["Arn"]}
    sts = boto3.client("sts")
    # Jeton OIDC signé par AWS (IAM outbound identity federation)
    azure_jwt = sts.get_web_identity_token(Audience=["api://AzureADTokenExchange"], SigningAlgorithm="RS256",
                                           DurationSeconds=300)["WebIdentityToken"]
    tenant, client_id = os.environ["AZURE_TENANT_ID"], os.environ["AZURE_CLIENT_ID"]
    r = httpx.post(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token", data={
        "client_id": client_id, "grant_type": "client_credentials", "scope": "https://ai.azure.com/.default",
        "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer", "client_assertion": azure_jwt})
    out["azure"] = {k: _claims(r.json()["access_token"]).get(k) for k in ("appid", "oid", "tid")} if r.is_success else r.text
    audience = f"//iam.googleapis.com/{os.environ['GCP_WIF_PROVIDER']}"
    gcp_jwt = sts.get_web_identity_token(Audience=[audience], SigningAlgorithm="RS256",
                                         DurationSeconds=300)["WebIdentityToken"]
    r = httpx.post("https://sts.googleapis.com/v1/token", json={
        "grantType": "urn:ietf:params:oauth:grant-type:token-exchange", "audience": audience,
        "scope": "https://www.googleapis.com/auth/cloud-platform", "requestedTokenType": "urn:ietf:params:oauth:token-type:access_token",
        "subjectToken": gcp_jwt, "subjectTokenType": "urn:ietf:params:oauth:token-type:jwt"})
    out["gcp"] = "jeton fédéré obtenu (principal de la pool AWS)" if r.is_success else r.text
    return out
