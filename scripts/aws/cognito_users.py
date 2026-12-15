"""Clients de test de l'annuaire Cognito (module 5.1) et leurs jetons d'accès.

Un utilisateur Cognito par client de démo ; son attribut custom:customer_id est recopié dans le jeton d'accès (claim
`customer_id`) par la Lambda de pré-génération de jeton. Le mot de passe commun est TEST_PASSWORD, dans le .env
(généré au premier `make aws-users-create`, jamais affiché).
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

import boto3

ROOT = Path(__file__).parents[2]
STATE = ROOT / ".aws-manual.env"
# Utilisateur Cognito -> (client, nom affiché). Personnages fictifs de la formation.
USERS = {"sarah": ("C001", "Sarah Martin"), "karim": ("C002", "Karim Benali"), "ops": ("OPS", "Opérateur ShopAssist")}
BY_CUSTOMER = {customer: user for user, (customer, _) in USERS.items()}


def _value(path: Path, key: str) -> str | None:
    if not path.exists():
        return None
    m = re.search(rf"^{key}=(.*)$", path.read_text(), re.M)
    return m.group(1).strip() if m else None


def jwt_enabled() -> bool:
    """Orchestrateur passé en authentification JWT (make aws-orchestrator-jwt) : les appelants présentent un jeton."""
    return _value(STATE, "ORCHESTRATOR_JWT") == "1"


@lru_cache(maxsize=8)
def access_token(user: str) -> str:
    """Jeton d'accès Cognito d'un client de test (USER_PASSWORD_AUTH, client « console »)."""
    client_id = _value(STATE, "COGNITO_CLIENT_ID")
    password = os.getenv("TEST_PASSWORD") or _value(ROOT / ".env", "TEST_PASSWORD")
    if not client_id or not password:
        raise SystemExit("Clients de test absents : lancer make aws-users-create")
    idp = boto3.client("cognito-idp", region_name=os.getenv("AWS_REGION", "eu-central-1"))
    r = idp.initiate_auth(AuthFlow="USER_PASSWORD_AUTH", ClientId=client_id,
                          AuthParameters={"USERNAME": user, "PASSWORD": password})
    return r["AuthenticationResult"]["AccessToken"]


def token_for_customer(customer: str) -> str | None:
    """Jeton du client de démo (C001 -> sarah…) quand l'orchestrateur exige un JWT ; None sinon."""
    if not jwt_enabled() or customer not in BY_CUSTOMER:
        return None
    return access_token(BY_CUSTOMER[customer])
