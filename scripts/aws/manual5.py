"""Version manuelle AWS du module 5 (méthode hybride) : Identity, Policy, IAM, observabilité, évaluations, coûts.

Mêmes règles que scripts/aws/manual.py (module 4) : sortie courte, sans ARN complet, numéro de compte, e-mail, jeton
ni secret ; commandes non interactives et relançables ; identifiants rangés dans `.aws-manual.env`.

    python3 scripts/aws/manual5.py users-create
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import secrets
import sys
import time
import zipfile
from pathlib import Path

import httpx
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).parent))
from cognito_users import USERS, access_token  # noqa: E402
from manual import (PREFIX, REGION, ROOT, account_id, agentcore, client, ensure_role, load_state,  # noqa: E402
                    need, save_state, say, wait_for)

PROJECT = ROOT / "agentcore" / "agentcore.json"
ENV = ROOT / ".env"


def _project() -> dict:
    return json.loads(PROJECT.read_text())


def _save_project(cfg: dict) -> None:
    PROJECT.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")


def _runtime(cfg: dict, name: str) -> dict:
    return next(r for r in cfg["runtimes"] if r["name"] == name)


def _allow_header(runtime: dict, header: str) -> None:
    allow = runtime.setdefault("requestHeaderAllowlist", [])
    if header not in allow:
        allow.append(header)


# --- 5.1 Identity -------------------------------------------------------------------------------------
TOKEN_CLAIMS = '''
def handler(event, context):
    """Pré-génération de jeton (V2) : recopie custom:customer_id dans les jetons d'accès et d'identité."""
    customer = event["request"]["userAttributes"].get("custom:customer_id")
    if customer:
        claims = {"claimsToAddOrOverride": {"customer_id": customer}}
        event["response"]["claimsAndScopeOverrideDetails"] = {"accessTokenGeneration": claims,
                                                              "idTokenGeneration": claims}
    return event
'''


def test_password() -> str:
    """Mot de passe des clients de test : TEST_PASSWORD du .env, créé s'il manque (politique Cognito : majuscule,
    minuscule, chiffre, symbole). Jamais affiché."""
    text = ENV.read_text() if ENV.exists() else ""
    m = re.search(r"^TEST_PASSWORD=(.+)$", text, re.M)
    if m:
        return m.group(1).strip()
    value = secrets.token_urlsafe(18) + "Aa1!"
    ENV.write_text(text.rstrip("\n") + f"\nTEST_PASSWORD={value}\n")
    ENV.chmod(0o600)
    return value


def _token_lambda(pool_arn: str) -> str:
    lam, name = client("lambda"), f"{PREFIX}-token-claims"
    role = ensure_role(f"{name}-role", "lambda.amazonaws.com",
                       managed=["arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("app.py", TOKEN_CLAIMS)
    try:
        arn = lam.update_function_code(FunctionName=name, ZipFile=buf.getvalue())["FunctionArn"]
    except lam.exceptions.ResourceNotFoundException:
        arn = lam.create_function(FunctionName=name, Runtime="python3.12", Role=role, Handler="app.handler",
                                  Code={"ZipFile": buf.getvalue()}, Timeout=5, MemorySize=128,
                                  Tags={"Project": PREFIX})["FunctionArn"]
    lam.get_waiter("function_active_v2").wait(FunctionName=name)
    try:
        lam.add_permission(FunctionName=name, StatementId="cognito-pre-token", Action="lambda:InvokeFunction",
                           Principal="cognito-idp.amazonaws.com", SourceArn=pool_arn)
    except lam.exceptions.ResourceConflictException:
        pass
    return arn


# Réglages de l'annuaire renvoyés à UpdateUserPool : sans eux, l'appel les remettrait à leur valeur par défaut.
_POOL_KEYS = ("Policies", "DeletionProtection", "AutoVerifiedAttributes", "SmsVerificationMessage",
              "EmailVerificationMessage", "EmailVerificationSubject", "VerificationMessageTemplate",
              "SmsAuthenticationMessage", "UserAttributeUpdateSettings", "MfaConfiguration", "DeviceConfiguration",
              "EmailConfiguration", "SmsConfiguration", "UserPoolTags", "AdminCreateUserConfig",
              "UserPoolAddOns", "AccountRecoverySetting", "UserPoolTier")


def users_create(_a) -> None:
    """Clients de test Sarah (C001), Karim (C002) et l'opérateur (OPS), avec le claim customer_id dans leur jeton."""
    idp, pool = client("cognito-idp"), need("COGNITO_USER_POOL_ID", "aws-gateway-create")
    desc = idp.describe_user_pool(UserPoolId=pool)["UserPool"]
    if not any(a["Name"] == "custom:customer_id" for a in desc.get("SchemaAttributes", [])):
        idp.add_custom_attributes(UserPoolId=pool, CustomAttributes=[
            {"Name": "customer_id", "AttributeDataType": "String", "Mutable": True,
             "StringAttributeConstraints": {"MinLength": "1", "MaxLength": "32"}}])
    lam_arn = _token_lambda(desc["Arn"])
    if desc.get("LambdaConfig", {}).get("PreTokenGenerationConfig", {}).get("LambdaArn") != lam_arn:
        update = {k: desc[k] for k in _POOL_KEYS if desc.get(k) not in (None, {}, "")}
        lambdas = {k: v for k, v in desc.get("LambdaConfig", {}).items() if k != "PreTokenGeneration"}
        lambdas["PreTokenGenerationConfig"] = {"LambdaVersion": "V2_0", "LambdaArn": lam_arn}
        idp.update_user_pool(UserPoolId=pool, LambdaConfig=lambdas, **update)
    say(f"Annuaire {PREFIX}-customers : attribut customer_id, Lambda {PREFIX}-token-claims (claim dans le jeton)")
    password = test_password()
    for user, (customer, name) in USERS.items():
        try:
            idp.admin_create_user(UserPoolId=pool, Username=user, MessageAction="SUPPRESS", UserAttributes=[
                {"Name": "name", "Value": name}, {"Name": "custom:customer_id", "Value": customer}])
        except idp.exceptions.UsernameExistsException:
            idp.admin_update_user_attributes(UserPoolId=pool, Username=user, UserAttributes=[
                {"Name": "custom:customer_id", "Value": customer}])
        idp.admin_set_user_password(UserPoolId=pool, Username=user, Password=password, Permanent=True)
        say(f"  {user:<6} {name:<22} client {customer}")
    say("Mot de passe commun : TEST_PASSWORD dans le .env (jamais affiché)")


def token(a) -> None:
    """Jeton d'accès d'un client de test, seul sur la sortie standard : TOKEN=$(make -s aws-token USER=sarah)."""
    user = (a.rest or ["sarah"])[0]
    if user not in USERS:
        raise SystemExit(f"Utilisateur inconnu : {user} (connus : {', '.join(USERS)})")
    print(access_token(user))


def cognito_info(_a) -> None:
    pool = need("COGNITO_USER_POOL_ID", "aws-gateway-create")
    say(f"Discovery URL : https://cognito-idp.{REGION}.amazonaws.com/{pool}/.well-known/openid-configuration")
    say(f"Client console : {need('COGNITO_CLIENT_ID', 'aws-gateway-create')}  (mot de passe, sans secret)")
    say(f"Client agents  : {need('COGNITO_AGENTS_CLIENT_ID', 'aws-gateway-create')}  (client_credentials, secret dans Secrets Manager)")


def orchestrator_jwt(a) -> None:
    """Authentification entrante JWT sur le runtime orchestrator (agentcore.json), à appliquer par agentcore deploy.

    MODE=off revient à l'authentification IAM (SigV4). Un runtime accepte l'une ou l'autre, jamais les deux.
    """
    off = (a.rest or ["on"])[0] == "off"
    cfg = _project()
    orch, orders = _runtime(cfg, "orchestrator"), _runtime(cfg, "orders")
    if off:
        orch.pop("authorizerType", None)
        orch.pop("authorizerConfiguration", None)
        save_state(ORCHESTRATOR_JWT="0")
        _save_project(cfg)
        say("orchestrator : authentification IAM (SigV4) rétablie dans agentcore/agentcore.json")
    else:
        pool = need("COGNITO_USER_POOL_ID", "aws-gateway-create")
        clients = [need("COGNITO_CLIENT_ID", "aws-gateway-create"), need("COGNITO_AGENTS_CLIENT_ID", "aws-gateway-create")]
        orch["authorizerType"] = "CUSTOM_JWT"
        orch["authorizerConfiguration"] = {"customJwtAuthorizer": {
            "discoveryUrl": f"https://cognito-idp.{REGION}.amazonaws.com/{pool}/.well-known/openid-configuration",
            "allowedClients": clients}}
        _allow_header(orch, "Authorization")                     # le conteneur lit le claim customer_id du jeton
        _allow_header(orders, agentcore.USER_TOKEN_HEADER)       # jeton propagé jusqu'à l'agent Commandes
        save_state(ORCHESTRATOR_JWT="1")
        _save_project(cfg)
        say("orchestrator : authentification entrante CUSTOM_JWT (annuaire shopassist-customers)")
        say("  clients autorisés : console (clients finaux) et agents (service)")
        say("  en-tête Authorization transmis au conteneur ; jeton propagé à l'agent Commandes")
    say("À appliquer : agentcore deploy --region " + REGION)
    if load_state().get("API_SERVICE_ARN"):
        say("API sur ECS : relancer make aws-api-create pour qu'elle transmette le jeton du client")


QUESTION = "Où en est ma commande CMD-100001 ?"


def invoke_raw(_a) -> None:
    """Appel HTTPS direct de l'orchestrateur, avec ou sans jeton (TOKEN=…). Le jeton n'est jamais affiché."""
    bearer = os.getenv("TOKEN") or None
    url = agentcore.resolve("agentcore://orchestrator", mcp=True)
    headers = {agentcore.SESSION_HEADER: agentcore.session_id(), "Content-Type": "application/json"}
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    say(f"POST …/runtimes/<orchestrator>/invocations  {'avec' if bearer else 'sans'} jeton")
    r = httpx.post(url, headers=headers, json={"customer_id": "C001", "question": QUESTION}, timeout=180)
    say(f"HTTP {r.status_code} {r.reason_phrase}")
    if r.status_code == 401 and "www-authenticate" in r.headers:
        say("WWW-Authenticate : Bearer (jeton Cognito attendu)")
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.is_success:
        say(f"intent : {body.get('intent')}")
        say(f"réponse : {' '.join(str(body.get('answer', '')).split())[:220]}")
    elif body:
        say(f"message : {str(body.get('message') or body)[:160]}")


def identity_list(_a) -> None:
    """Fournisseurs d'identifiants (sans leur valeur) et identités de workload des runtimes."""
    ctl = client("bedrock-agentcore-control")
    say("Fournisseurs d'identifiants sortants (coffre de jetons AgentCore Identity) :")
    for p in ctl.list_api_key_credential_providers().get("credentialProviders", []):
        say(f"  {p['name']:<28} clé d'API   créé le {p['createdTime']:%d/%m/%Y}   valeur : jamais affichée")
    for p in ctl.list_oauth2_credential_providers().get("credentialProviders", []):
        say(f"  {p['name']:<28} OAuth2 ({p.get('credentialProviderVendor')})")
    names, token_ = [], None
    while True:
        r = ctl.list_workload_identities(**({"nextToken": token_} if token_ else {}))
        names += [w["name"] for w in r.get("workloadIdentities", [])]
        token_ = r.get("nextToken")
        if not token_:
            break
    ours = sorted(n for n in names if n.startswith(PREFIX))
    say(f"Identités de workload ({len(ours)} : une par runtime et une pour la passerelle, créées par AgentCore) :")
    for n in ours:
        say(f"  {n}")


# --- Entrée ------------------------------------------------------------------------------------------
COMMANDS = {
    "users-create": users_create, "token": token, "cognito-info": cognito_info,
    "orchestrator-jwt": orchestrator_jwt, "invoke-raw": invoke_raw, "identity-list": identity_list,
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=sorted(COMMANDS))
    ap.add_argument("rest", nargs="*")
    args = ap.parse_args()
    try:
        COMMANDS[args.command](args)
    except ClientError as exc:     # erreurs AWS : message court, sans ARN
        say(f"Erreur AWS : {exc.response['Error'].get('Code')} : {exc.response['Error'].get('Message', '')[:200]}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
