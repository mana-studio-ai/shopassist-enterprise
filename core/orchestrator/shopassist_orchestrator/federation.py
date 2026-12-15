"""Fédération d'identité sans clé (module 10.2) : l'orchestrateur, sur AWS, s'authentifie auprès d'Azure et de Google.

1. AWS STS signe un jeton OIDC (IAM outbound identity federation, `GetWebIdentityToken`, 5 minutes) dont le sujet est
   l'ARN du rôle d'exécution de l'orchestrateur.
2. Entra l'échange contre un jeton d'accès (identifiant fédéré de l'inscription `shopassist-orchestrator`).
3. Google l'échange contre un jeton fédéré (pool Workload Identity Federation `aws-shopassist`, fournisseur OIDC).

Variables : AZURE_TENANT_ID, AZURE_CLIENT_ID (Entra) · GCP_WIF_PROVIDER (projects/<n°>/locations/global/
workloadIdentityPools/<pool>/providers/<fournisseur>) et, en option, GCP_WIF_SERVICE_ACCOUNT pour emprunter
l'identité d'un compte de service quand un service n'accepte pas les jetons fédérés.
Aucune clé n'est lue ni stockée : seuls des jetons de courte durée, mis en cache jusqu'à une minute de leur expiration.
"""
from __future__ import annotations

import base64
import json
import os
import threading
import time

import httpx

ENTRA_EXCHANGE_AUDIENCE = "api://AzureADTokenExchange"
_CACHE: dict[tuple, tuple[str, float]] = {}
_LOCK = threading.Lock()


def claims(jwt: str) -> dict:
    """Charge utile d'un JWT, sans vérification (affichage et diagnostic uniquement)."""
    part = jwt.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def _cached(key: tuple, fetch) -> str:
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[1] - 60 > time.time():
            return hit[0]
    token, ttl = fetch()
    with _LOCK:
        _CACHE[key] = (token, time.time() + ttl)
    return token


def aws_web_identity_token(audience: str) -> str:
    """Jeton OIDC signé par AWS pour une audience donnée (RS256 : accepté par Entra et par Google)."""
    import boto3
    sts = boto3.client("sts", region_name=os.getenv("AWS_REGION", "eu-central-1"))
    return sts.get_web_identity_token(Audience=[audience], SigningAlgorithm="RS256",
                                      DurationSeconds=300)["WebIdentityToken"]


def entra_token(scope: str) -> str:
    """Jeton Entra de l'application `shopassist-orchestrator`, obtenu avec le jeton AWS en assertion de client."""
    tenant, client_id = os.environ["AZURE_TENANT_ID"], os.environ["AZURE_CLIENT_ID"]

    def fetch():
        r = httpx.post(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token", timeout=15, data={
            "client_id": client_id, "grant_type": "client_credentials", "scope": scope,
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": aws_web_identity_token(ENTRA_EXCHANGE_AUDIENCE)})
        r.raise_for_status()
        body = r.json()
        return body["access_token"], float(body.get("expires_in", 3600))

    return _cached(("entra", scope), fetch)


def gcp_token() -> str:
    """Jeton Google obtenu par Workload Identity Federation (puis emprunt d'identité si GCP_WIF_SERVICE_ACCOUNT)."""
    provider = os.environ["GCP_WIF_PROVIDER"]
    audience = f"//iam.googleapis.com/{provider}"

    def fetch():
        r = httpx.post("https://sts.googleapis.com/v1/token", timeout=15, json={
            "grantType": "urn:ietf:params:oauth:grant-type:token-exchange", "audience": audience,
            "scope": "https://www.googleapis.com/auth/cloud-platform",
            "requestedTokenType": "urn:ietf:params:oauth:token-type:access_token",
            "subjectToken": aws_web_identity_token(audience),
            "subjectTokenType": "urn:ietf:params:oauth:token-type:jwt"})
        r.raise_for_status()
        body = r.json()
        token, ttl = body["access_token"], float(body.get("expires_in", 3600))
        if sa := os.getenv("GCP_WIF_SERVICE_ACCOUNT"):
            r = httpx.post(f"https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/{sa}:generateAccessToken",
                           headers={"Authorization": f"Bearer {token}"}, timeout=15,
                           json={"scope": ["https://www.googleapis.com/auth/cloud-platform"], "lifetime": "3600s"})
            r.raise_for_status()
            token, ttl = r.json()["accessToken"], 3600.0
        return token, ttl

    return _cached(("gcp", provider, os.getenv("GCP_WIF_SERVICE_ACCOUNT", "")), fetch)


class EntraFederatedAuth(httpx.Auth):
    """En-tête Bearer Entra, obtenu sans secret à partir de l'identité AWS du runtime."""

    def __init__(self, scope: str):
        self.scope = scope

    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {entra_token(self.scope)}"
        yield request


class GcpFederatedAuth(httpx.Auth):
    """En-tête Bearer Google, obtenu sans clé à partir de l'identité AWS du runtime."""

    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {gcp_token()}"
        yield request
