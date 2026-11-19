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
    current = desc.get("LambdaConfig", {}).get("PreTokenGenerationConfig", {}).get("LambdaArn")
    # Annuaire créé par Terraform (5.6) : la Lambda du claim est déjà branchée, on la garde
    lam_arn = current if current and current.endswith(f":{PREFIX}-token-claims") else _token_lambda(desc["Arn"])
    if current != lam_arn:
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


# --- 5.2 Policy (Cedar) -------------------------------------------------------------------------------
ENGINE = f"{PREFIX}_policies"
CEDAR = ROOT / "agentcore" / "policies" / "cedar"
# Politique écrite en langage naturel, traduite en Cedar par AgentCore (StartPolicyGeneration).
NATURAL = ("Autoriser l'outil get_order_status de la cible orders-tools uniquement lorsque le paramètre "
           "customer_id de l'appel est égal au claim customer_id du jeton de l'utilisateur.")


def _gateway() -> dict:
    return client("bedrock-agentcore-control").get_gateway(gatewayIdentifier=need("GATEWAY_ID", "aws-gateway-create"))


def _engine(ctl) -> dict:
    """Moteur de politiques shopassist_policies (créé s'il manque)."""
    engines, tok = [], None
    while True:
        r = ctl.list_policy_engines(**({"nextToken": tok} if tok else {}))
        engines += r.get("policyEngines", [])
        tok = r.get("nextToken")
        if not tok:
            break
    found = next((e for e in engines if e["name"] == ENGINE), None)
    if found is None:
        found = ctl.create_policy_engine(name=ENGINE, description="Politiques Cedar des outils ShopAssist",
                                         tags={"Project": PREFIX})
    eid = found["policyEngineId"]
    wait_for(lambda: ctl.get_policy_engine(policyEngineId=eid)["status"], ready=("ACTIVE",), what="Moteur de politiques")
    save_state(POLICY_ENGINE_ID=eid)
    return ctl.get_policy_engine(policyEngineId=eid)


def _policies(ctl, eid: str) -> dict[str, dict]:
    out, tok = {}, None
    while True:
        r = ctl.list_policies(policyEngineId=eid, **({"nextToken": tok} if tok else {}))
        out.update({p["name"]: p for p in r.get("policies", [])})
        tok = r.get("nextToken")
        if not tok:
            break
    return out


def _show_cedar(statement: str, gateway_arn: str) -> None:
    for line in statement.replace(gateway_arn, "<passerelle shopassist-gateway>").strip().splitlines()[:14]:
        say(f"    {line}")


def _statement(definition: dict) -> str:
    """Texte Cedar d'une définition : l'API renvoie « policy » pour une proposition générée, « cedar » sinon."""
    return (definition.get("cedar") or definition.get("policy") or {}).get("statement", "")


def _generate(ctl, eid: str, gateway_arn: str) -> dict | None:
    """Traduction de NATURAL en Cedar par AgentCore, affichée avec son verdict de validation (toujours relire)."""
    gen = ctl.start_policy_generation(policyEngineId=eid, name=f"gen_{int(time.time())}",
                                      resource={"arn": gateway_arn}, content={"rawText": NATURAL})
    gid = gen["policyGenerationId"]
    status = wait_for(lambda: ctl.get_policy_generation(policyEngineId=eid, policyGenerationId=gid)["status"],
                      ready=("GENERATED",), failed=("GENERATE_FAILED",), timeout=300, what="Génération Cedar")
    assets = ctl.list_policy_generation_assets(policyEngineId=eid, policyGenerationId=gid).get("policyGenerationAssets", [])
    say(f"Génération en langage naturel : {status}, {len(assets)} proposition(s)")
    if not assets:
        return None
    asset = assets[0]
    statement = _statement(asset.get("definition", {}))
    say("  Cedar généré par AgentCore (à relire avant de l'appliquer) :")
    _show_cedar(statement, gateway_arn)
    findings = asset.get("findings") or []
    problems = [f for f in findings if f.get("type") != "VALID"]
    verdict = "valide" if statement and not problems else "NON valide"
    detail = " ; ".join(f"{f.get('type')} {f.get('description') or ''}".strip() for f in problems)
    say(f"  Validation : {verdict}" + (f" ({detail[:150]})" if detail else " (aucun constat)"))
    return {"generation": gid, "statement": statement, **asset} if verdict == "valide" else None


def _compare(generated: str) -> str:
    """Écart entre le Cedar généré et celui du dépôt, en une phrase (moment « toujours relire le Cedar »)."""
    repo = (CEDAR / "client_get_order_status.cedar").read_text()
    norm = lambda t: " ".join(t.replace("(", " ( ").replace(")", " ) ").split())
    gaps = []
    if "principal is AgentCore::OAuthUser" in repo and "principal is AgentCore::OAuthUser" not in generated:
        gaps.append("le dépôt limite en plus le principal aux utilisateurs OAuth (principal is AgentCore::OAuthUser)")
    if 'context.input.customer_id == principal.getTag("customer_id")' not in norm(generated).replace(" ( ", "(").replace(" ) ", ")"):
        gaps.append("condition sur customer_id différente")
    return "mêmes action, ressource et condition" + (" ; " + " ; ".join(gaps) if gaps else "")


def _create(ctl, eid: str, name: str, definition: dict, known: dict) -> tuple[str, bool]:
    """Crée la politique si elle manque (ou la recrée si sa création a échoué) ; renvoie (état, succès)."""
    current = known.get(name)
    if current:
        status = ctl.get_policy(policyEngineId=eid, policyId=current["policyId"])["status"]
        if status != "CREATE_FAILED":
            return "existe déjà", True
        ctl.delete_policy(policyEngineId=eid, policyId=current["policyId"])
        wait_until_gone = time.time() + 120
        while name in _policies(ctl, eid) and time.time() < wait_until_gone:
            time.sleep(5)
    p = ctl.create_policy(policyEngineId=eid, name=name, definition=definition, validationMode="FAIL_ON_ANY_FINDINGS",
                          description="Politique ShopAssist (module 5.2)")
    while True:
        got = ctl.get_policy(policyEngineId=eid, policyId=p["policyId"])
        if got["status"] == "ACTIVE":
            return "active", True
        if got["status"].endswith("FAILED"):
            return f"échec : {'; '.join(got.get('statusReasons') or [])[:160]}", False
        time.sleep(5)


def policy_create(_a) -> None:
    """Moteur shopassist_policies, politique get_order_status générée en langage naturel, et les autres outils.

    Relançable : les politiques actives sont gardées, celles en échec de création sont recréées.
    """
    ctl = client("bedrock-agentcore-control")
    gateway_arn = _gateway()["gatewayArn"]
    eid = _engine(ctl)["policyEngineId"]
    say(f"Moteur de politiques {ENGINE} : ACTIVE (refus par défaut : un outil sans politique est bloqué)")
    known = _policies(ctl, eid)
    say(f"Demande : « {NATURAL} »")
    generated = _generate(ctl, eid, gateway_arn)
    if generated:
        say(f"  Comparé au dépôt : {_compare(generated['statement'])}")
        definition = {"policyGeneration": {"policyGenerationId": generated["generation"],
                                           "policyGenerationAssetId": generated["policyGenerationAssetId"]}}
        source = "générée"
    else:
        statement = (CEDAR / "client_get_order_status.cedar").read_text().replace("{{GATEWAY_ARN}}", gateway_arn)
        definition = {"cedar": {"statement": statement}}
        source = "Cedar du dépôt"
    ok = True
    state, done = _create(ctl, eid, "client_get_order_status", definition, known)
    ok &= done
    say(f"  {'client_get_order_status':<32} {state}" + ("" if state == "existe déjà" else f" ({source})"))
    for path in sorted(CEDAR.glob("*.cedar")):
        if path.stem == "client_get_order_status":
            continue
        statement = path.read_text().replace("{{GATEWAY_ARN}}", gateway_arn)
        state, done = _create(ctl, eid, path.stem, {"cedar": {"statement": statement}}, known)
        ok &= done
        say(f"  {path.stem:<32} {state}")
    if not ok:
        raise SystemExit("Une politique n'a pas pu être créée : corriger son Cedar puis relancer make aws-policy-create")
    say("Prochaine étape : make aws-policy-attach MODE=LOG_ONLY")


def _gateway_role_allows_policy(gw: dict, engine_arn: str) -> None:
    """Droits du rôle de la passerelle pour interroger le moteur de politiques (sinon tout appel est refusé)."""
    role = gw["roleArn"].rsplit("/", 1)[-1]
    client("iam").put_role_policy(RoleName=role, PolicyName=f"{PREFIX}-gateway-policy-engine", PolicyDocument=json.dumps({
        "Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": [
            "bedrock-agentcore:AuthorizeAction", "bedrock-agentcore:PartiallyAuthorizeActions",
            "bedrock-agentcore:GetPolicyEngine"], "Resource": [engine_arn, gw["gatewayArn"]]}]}))


_GATEWAY_KEYS = ("description", "protocolConfiguration", "authorizerConfiguration", "kmsKeyArn",
                 "interceptorConfigurations", "exceptionLevel")


def _gateway_logs(gw: dict) -> str:
    """Journaux applicatifs de la passerelle vers CloudWatch (décisions de Policy) ; renvoie le groupe de journaux."""
    logs, name = client("logs"), f"{PREFIX}-gateway"
    group = f"/aws/vendedlogs/bedrock-agentcore/gateway/{name}"
    try:
        logs.create_log_group(logGroupName=group, tags={"Project": PREFIX})
        logs.put_retention_policy(logGroupName=group, retentionInDays=30)
    except logs.exceptions.ResourceAlreadyExistsException:
        pass
    group_arn = f"arn:aws:logs:{REGION}:{account_id()}:log-group:{group}"
    logs.put_delivery_source(name=f"{name}-logs", resourceArn=gw["gatewayArn"], logType="APPLICATION_LOGS")
    dest = logs.put_delivery_destination(name=f"{name}-logs-cw",
                                         deliveryDestinationConfiguration={"destinationResourceArn": group_arn})
    try:
        logs.create_delivery(deliverySourceName=f"{name}-logs", deliveryDestinationArn=dest["deliveryDestination"]["arn"])
    except logs.exceptions.ConflictException:
        pass
    save_state(GATEWAY_LOG_GROUP=group)
    return group


def policy_attach(a) -> None:
    """Attache le moteur à la passerelle : MODE=LOG_ONLY (décisions journalisées) ou ENFORCE (refus appliqués)."""
    mode = ((a.rest or ["LOG_ONLY"])[0]).upper()
    if mode not in ("LOG_ONLY", "ENFORCE"):
        raise SystemExit("MODE=LOG_ONLY ou MODE=ENFORCE")
    ctl = client("bedrock-agentcore-control")
    engine = ctl.get_policy_engine(policyEngineId=need("POLICY_ENGINE_ID", "aws-policy-create"))
    gw = _gateway()
    _gateway_role_allows_policy(gw, engine["policyEngineArn"])
    try:
        group = _gateway_logs(gw)
        say(f"Journaux de la passerelle : {group}")
    except Exception as exc:          # la passerelle fonctionne sans ; les décisions restent visibles en métriques
        say(f"Journaux de la passerelle non activés ({type(exc).__name__}) : décisions en métriques seulement")
    time.sleep(10)                                               # propagation IAM du nouveau droit
    params = {k: gw[k] for k in _GATEWAY_KEYS if gw.get(k)}
    ctl.update_gateway(gatewayIdentifier=gw["gatewayId"], name=gw["name"], roleArn=gw["roleArn"],
                       protocolType=gw["protocolType"], authorizerType=gw["authorizerType"],
                       policyEngineConfiguration={"arn": engine["policyEngineArn"], "mode": mode}, **params)
    status = wait_for(lambda: ctl.get_gateway(gatewayIdentifier=gw["gatewayId"])["status"], what="Passerelle")
    history = [x for x in load_state().get("POLICY_MODES", "").split(",") if x][-9:]
    save_state(POLICY_MODE=mode, POLICY_MODES=",".join(history + [f"{int(time.time())}:{mode}"]))
    say(f"Passerelle {gw['name']} : {status}, moteur {ENGINE} en mode {mode}")
    say("  LOG_ONLY : tout passe, les refus sont journalisés (« would deny »)" if mode == "LOG_ONLY"
        else "  ENFORCE : un appel d'outil non autorisé est refusé par la passerelle")


def _flatten(d, prefix=""):
    if isinstance(d, dict):
        for k, v in d.items():
            yield from _flatten(v, f"{prefix}{k}.")
    else:
        yield prefix.rstrip("."), d


def _customer_of(sub: str, cache: dict) -> str:
    """Client (custom:customer_id) d'un utilisateur Cognito, d'après le sub du principal Cedar."""
    if sub not in cache:
        cache[sub] = "?"
        pool = load_state().get("COGNITO_USER_POOL_ID")
        if pool:
            users = client("cognito-idp").list_users(UserPoolId=pool, Filter=f'sub = "{sub}"').get("Users", [])
            attrs = {x["Name"]: x["Value"] for u in users for x in u.get("Attributes", [])}
            cache[sub] = attrs.get("custom:customer_id") or ("service" if not users else "?")
    return cache[sub]


def _mode_at(ts: float, history: list[tuple[float, str]]) -> str:
    mode = "?"
    for since, m in history:
        if since <= ts:
            mode = m
    return mode


def policy_decisions(a) -> None:
    """Dernières décisions de Policy, reconstituées requête par requête depuis les journaux de la passerelle.

    Le mode se déduit de la suite de la requête : refus appliqué (« Tool Execution Denied ») = ENFORCE ; outil
    exécuté malgré un refus = LOG_ONLY (« would deny »). Pour un ALLOW, le mode est celui en vigueur à cet instant
    (historique tenu par make aws-policy-attach).
    """
    limit = int((a.rest or ["8"])[0])
    state = load_state()
    group = state.get("GATEWAY_LOG_GROUP")
    if not group:
        say("Journaux de la passerelle non activés : lancer make aws-policy-attach")
        return
    history = [(float(t), m) for t, m in (x.split(":") for x in state.get("POLICY_MODES", "").split(",") if ":" in x)]
    logs, start = client("logs"), int((time.time() - 3 * 3600) * 1000)
    requests: dict[str, dict] = {}
    kw = {"logGroupName": group, "startTime": start}
    while True:
        r = logs.filter_log_events(**kw)
        for e in r.get("events", []):
            try:
                rec = json.loads(e["message"])
            except ValueError:
                continue
            body, rid = rec.get("body") or {}, rec.get("request_id")
            req = requests.setdefault(rid, {"ts": e["timestamp"] / 1000})
            log = str(body.get("log", ""))
            if m := re.search(r"name=([\w-]+___[\w-]+)", str(body.get("requestBody", ""))):
                req["tool"] = m.group(1)
                if c := re.search(r"customer_id=(\w+)", str(body.get("requestBody", ""))):
                    req["asked"] = c.group(1)
            if isinstance(body.get("policy"), dict):
                req["policy"], req["ts"] = body["policy"], e["timestamp"] / 1000
            if log.startswith("Executing tool"):
                req["executed"] = True
            if log.startswith("Tool Execution Denied"):
                req["enforced"] = True
        if not r.get("nextToken"):
            break
        kw["nextToken"] = r["nextToken"]
    rows, cache, last = [], {}, None
    for req in sorted((x for x in requests.values() if x.get("policy") and x.get("tool")), key=lambda x: x["ts"]):
        pol = req["policy"]
        decision = pol.get("decision", "?")
        mode = _mode_at(req["ts"], history)
        if decision == "DENY" and (req.get("enforced") or req.get("executed")):
            mode = "ENFORCE" if req.get("enforced") else "LOG_ONLY"     # déduit de la suite de la requête
        elif mode == "?":
            mode = last or state.get("POLICY_MODE", "?")                # avant l'historique : dernier mode connu
        last = mode
        who = _customer_of(pol.get("principal", {}).get("entityId", ""), cache)
        if decision == "DENY" and not pol.get("determiningPolicies"):
            why = f"aucune politique ne l'autorise pour {who} → {req.get('asked', '?')}"
        else:
            why = "politique " + ", ".join(x.rsplit("-", 1)[0] for x in pol.get("determiningPolicies", []))
        label = "WOULD DENY" if decision == "DENY" and mode == "LOG_ONLY" else decision
        rows.append((req["ts"], mode, label, req["tool"], why))
    shown = rows[-limit:]
    say(f"Décisions de Policy (3 dernières heures) : {len(rows)}, dont {len(shown)} affichées")
    for ts, mode, label, tool, why in shown:
        say(f"  {time.strftime('%H:%M:%S', time.localtime(ts))}  {mode:<8} {label:<10} {tool:<38} {why}"[:150])
    count = lambda m, d: sum(1 for r in shown if r[1] == m and r[2] == d)
    say(f"Sur ces lignes : LOG_ONLY {count('LOG_ONLY', 'WOULD DENY')} would deny · "
        f"ENFORCE {count('ENFORCE', 'DENY')} deny · {sum(1 for r in shown if r[2] == 'ALLOW')} allow")


# --- 5.3 IAM ------------------------------------------------------------------------------------------
def _short_resource(r: str) -> str:
    """Ressource IAM lisible, sans numéro de compte : « profil eu.amazon.nova-2-lite-v1:0 », « garde-fou … »."""
    if r == "*":
        return "*"
    m = re.match(r"arn:aws[a-z-]*:([a-z0-9-]+):([a-z0-9*-]*):(\d{12}|\*|):(.+)", r)
    if not m:
        return r
    service, rest = m.group(1), m.group(4)
    labels = [("inference-profile/", "profil "), ("foundation-model/", "modèle "), ("guardrail-profile/", "profil de garde-fou "),
              ("guardrail/", "garde-fou "), ("knowledge-base/", "base de connaissances "), ("runtime/", "runtime "),
              ("memory/", "mémoire "), ("code-interpreter-custom/", "code interpreter "), ("gateway/", "passerelle "),
              ("workload-identity-directory/", "identité "), ("token-vault/", "coffre de jetons "),
              ("secret:", "secret "), ("log-group:", "journaux "), ("repository/", "dépôt ECR ")]
    for prefix, label in labels:
        if rest.startswith(prefix):
            return label + rest[len(prefix):]
    if service == "kms" and rest.startswith("key/"):
        return f"clé KMS {rest[4:12]}…"
    return f"{service}:{rest}"


def iam_show(a) -> None:
    """Droits du rôle d'exécution d'un runtime, en résumé : actions → ressources (sans ARN complet)."""
    agent = (a.rest or ["orders"])[0]
    arn = agentcore._resolve_arn(agent)
    runtime = client("bedrock-agentcore-control").get_agent_runtime(agentRuntimeId=arn.rsplit("/", 1)[-1])
    role = runtime["roleArn"].rsplit("/", 1)[-1]
    iam = client("iam")
    docs = [iam.get_role_policy(RoleName=role, PolicyName=n)["PolicyDocument"]
            for n in iam.list_role_policies(RoleName=role)["PolicyNames"]]
    for p in iam.list_attached_role_policies(RoleName=role)["AttachedPolicies"]:
        pol = iam.get_policy(PolicyArn=p["PolicyArn"])["Policy"]
        docs.append(iam.get_policy_version(PolicyArn=p["PolicyArn"], VersionId=pol["DefaultVersionId"])["PolicyVersion"]["Document"])
    grouped: dict[tuple, set] = {}
    for doc in docs:
        statements = doc["Statement"] if isinstance(doc["Statement"], list) else [doc["Statement"]]
        for st in statements:
            if st.get("Effect") != "Allow":
                continue
            actions = st.get("Action", [])
            actions = [actions] if isinstance(actions, str) else actions
            resources = st.get("Resource", [])
            resources = [resources] if isinstance(resources, str) else resources
            key = tuple(sorted({_short_resource(r) for r in resources}))
            grouped.setdefault(key, set()).update(actions)
    say(f"Runtime {agent} : rôle d'exécution, {sum(len(v) for v in grouped.values())} actions autorisées")
    lines = []
    for resources, actions in sorted(grouped.items(), key=lambda kv: sorted(kv[1])[0]):
        by_service: dict[str, list[str]] = {}
        for act in sorted(actions):
            svc, _, name = act.partition(":")
            by_service.setdefault(svc, []).append(name)
        acts = " ; ".join(f"{svc}:{','.join(names)}" for svc, names in by_service.items())
        res = ", ".join(resources[:3]) + (f" (+{len(resources) - 3})" if len(resources) > 3 else "")
        lines.append(f"  {acts[:70]}{'…' if len(acts) > 70 else ''}\n      → {res[:90]}")
    for line in lines[:9]:
        say(line)
    if len(lines) > 9:
        say(f"  … et {len(lines) - 9} autre(s) groupe(s)")


# --- 5.4 Observabilité --------------------------------------------------------------------------------
def transaction_search(_a) -> None:
    """Transaction Search (une fois par compte) : les segments X-Ray vont dans CloudWatch Logs (aws/spans)."""
    xray, logs = client("xray"), client("logs")
    current = xray.get_trace_segment_destination()
    if current.get("Destination") == "CloudWatchLogs" and current.get("Status") == "ACTIVE":
        say("Transaction Search : déjà active (destination CloudWatch Logs, groupe aws/spans)")
    else:
        acct = account_id()
        logs.put_resource_policy(policyName="shopassist-transaction-search", policyDocument=json.dumps({
            "Version": "2012-10-17", "Statement": [{
                "Sid": "TransactionSearchXRayAccess", "Effect": "Allow", "Principal": {"Service": "xray.amazonaws.com"},
                "Action": "logs:PutLogEvents",
                "Resource": [f"arn:aws:logs:{REGION}:{acct}:log-group:aws/spans:*",
                             f"arn:aws:logs:{REGION}:{acct}:log-group:/aws/application-signals/data:*"],
                "Condition": {"ArnLike": {"aws:SourceArn": f"arn:aws:xray:{REGION}:{acct}:*"},
                              "StringEquals": {"aws:SourceAccount": acct}}}]}))
        if current.get("Destination") != "CloudWatchLogs":
            xray.update_trace_segment_destination(Destination="CloudWatchLogs")
        say("Transaction Search : activation lancée (droit d'écriture de X-Ray dans aws/spans, destination CloudWatch Logs)")
        say("  premières traces consultables après une dizaine de minutes")
    rules = {r["Name"]: r for r in xray.get_indexing_rules().get("IndexingRules", [])}
    pct = rules.get("Default", {}).get("Rule", {}).get("Probabilistic", {}).get("DesiredSamplingPercentage")
    say(f"Indexation des spans : {pct if pct is not None else 1} % (règle Default ; toutes les traces sont conservées)")
    say("Console : CloudWatch > GenAI Observability > Bedrock AgentCore")


def _orchestrator_group() -> str:
    runtime_id = agentcore._resolve_arn("orchestrator").rsplit("/", 1)[-1]
    return f"/aws/bedrock-agentcore/runtimes/{runtime_id}-DEFAULT"


def _insights(groups: list[str], query: str, hours: float = 6) -> list[dict]:
    logs = client("logs")
    groups = [g for g in groups if logs.describe_log_groups(logGroupNamePrefix=g).get("logGroups")]
    if not groups:
        return []
    qid = logs.start_query(logGroupNames=groups, startTime=int(time.time() - hours * 3600), endTime=int(time.time()),
                           queryString=query, limit=1000)["queryId"]
    while True:
        r = logs.get_query_results(queryId=qid)
        if r["status"] in ("Complete", "Failed", "Cancelled", "Timeout"):
            break
        time.sleep(1)
    return [{f["field"]: f["value"] for f in row} for row in r.get("results", [])]


def _span_tokens(attrs: dict) -> tuple[int | None, int | None]:
    def first(*keys):
        return next((int(attrs[k]) for k in keys if str(attrs.get(k, "")).isdigit()), None)
    return (first("gen_ai.usage.input_tokens", "gen_ai.usage.prompt_tokens", "llm.token_count.prompt"),
            first("gen_ai.usage.output_tokens", "gen_ai.usage.completion_tokens", "llm.token_count.completion"))


def _runtime_groups() -> list[str]:
    """Groupes de journaux des runtimes actuels (où AgentCore range les spans de chaque agent) et aws/spans."""
    groups = ["aws/spans"]
    for rt in ("orchestrator", "orders", "knowledge", "refund", "analyst", "mcp_orders"):
        try:
            groups.append(f"/aws/bedrock-agentcore/runtimes/{agentcore._resolve_arn(rt).rsplit('/', 1)[-1]}-DEFAULT")
        except Exception:
            pass
    return groups


_RUNTIME = re.compile(r"runtime(?:%2F|/)[a-z]+_[a-z0-9]+_([a-z_]+)-")
_SHORT_MODEL = re.compile(r"(?:eu|us|global)\.amazon\.(nova-[a-z0-9-]+?)(?:-v\d.*)?$")


def _model_of(span: dict) -> str:
    """Identifiant du modèle d'un span d'appel : attribut gen_ai.request.model, sinon fin du nom du span."""
    a = span.get("attributes") or {}
    model = str(a.get("gen_ai.request.model") or "")
    name = span.get("name", "")
    if not model and (name.startswith("chat ") or name.startswith("generate_content ")):
        model = name.split(" ", 1)[1].rsplit("/", 1)[-1]
    model = model.rsplit("/", 1)[-1]                 # ADK (LiteLLM) : bedrock/converse/eu.amazon.nova-…
    return model if "nova" in model or "." in model else ""


def _cost_eur(model: str, entree: int, sortie: int) -> float:
    import yaml
    prices = yaml.safe_load((ROOT / "config" / "prices.yaml").read_text())
    entry = (prices.get("by_model") or {}).get(model)
    if not entry:
        return 0.0
    return (entree * entry["in_usd"] + sortie * entry["out_usd"]) / 1e6 * float(prices.get("usd_eur", 1.0))


def _gateway_decisions(start_ms: int, end_ms: int) -> list[tuple[float, str, str]]:
    """Décisions de Policy (heure, outil, ALLOW/DENY) des appels d'outils de la passerelle sur une fenêtre."""
    group = load_state().get("GATEWAY_LOG_GROUP")
    if not group:
        return []
    reqs: dict[str, dict] = {}
    for e in client("logs").filter_log_events(logGroupName=group, startTime=start_ms - 2000, endTime=end_ms + 2000,
                                              limit=500).get("events", []):
        try:
            rec = json.loads(e["message"])
        except ValueError:
            continue
        body, r = rec.get("body") or {}, reqs.setdefault(rec.get("request_id"), {})
        if m := re.search(r"name=[\w-]+___([\w-]+)", str(body.get("requestBody", ""))):
            r["tool"] = m.group(1)
        if isinstance(body.get("policy"), dict):
            r["decision"], r["ts"] = body["policy"].get("decision"), e["timestamp"] / 1000
    return [(r["ts"], r["tool"], r["decision"]) for r in reqs.values() if r.get("tool") and r.get("decision")]


def _service(span: dict) -> str:
    name = (span.get("resource") or {}).get("attributes", {}).get("service.name", "")
    m = re.match(r"[a-z]+_[a-z0-9]+_([a-z_]+)\.", name)
    return m.group(1) if m else name


def _url(span: dict) -> str:
    a = span.get("attributes") or {}
    return str(a.get("url.full") or a.get("http.url") or "")


class _Tree:
    """Arbre lisible d'une trace : spans techniques masqués, noms parlants, appels mémoire regroupés."""

    HIDDEN = ("_send_request", "_check_jsonrpc_response", "ListAgentRuntimes", "botocore.credentials")

    def __init__(self, spans: list[dict]):
        self.spans = {s["spanId"]: s for s in spans}
        self.children: dict[str | None, list[dict]] = {}
        for s in spans:
            parent = s.get("parentSpanId") if s.get("parentSpanId") in self.spans else None
            self.children.setdefault(parent, []).append(s)
        for v in self.children.values():
            v.sort(key=lambda x: int(x.get("startTimeUnixNano") or 0))

    def descendants(self, span: dict):
        for c in self.children.get(span["spanId"], []):
            yield c
            yield from self.descendants(c)

    def agent_label(self, span: dict) -> str | None:
        """Spans d'un agent appelé en A2A : seules les étapes utiles (modèle, outil, base, garde-fou) sont gardées."""
        name = span.get("name", "")
        model = _model_of(span)
        if model and (name.startswith("chat ") or name.startswith("generate_content")):
            m = _SHORT_MODEL.search(model)
            return f"chat {m.group(1) if m else model}"
        if name.startswith("execute_tool "):
            tool = name.split(" ", 1)[1]
            via = any("tools/call" in d.get("name", "") for d in self.descendants(span))
            return f"tool {tool}" + (" (gateway → MCP)" if via else "")
        if name.endswith("Agent Runtime.Retrieve"):
            return "base de connaissances (Retrieve)"
        if "ApplyGuardrail" in name:
            return "garde-fou"
        return None

    def label(self, span: dict) -> str | None:
        """Nom affiché, ou None pour masquer le span (ses enfants remontent d'un niveau)."""
        name, svc = span.get("name", ""), _service(span)
        if svc not in ("orchestrator", ""):
            return self.agent_label(span)
        if any(h in name for h in self.HIDDEN) or name.startswith(("invoke_agent LangGraph", "execute_tool ask_")):
            return None                       # execute_tool ask_<agent>_agent : porte l'appel A2A pour le juge (5.5)
        if name.startswith("chat "):
            model = _SHORT_MODEL.search(name.split(" ", 1)[1])
            short = model.group(1) if model else name[5:]
            return f"chat {short}" + (" (routage)" if svc == "orchestrator" and "micro" in short else "")
        if "send_message" in name and "a2a.server" not in name:
            target = next((m.group(1) for d in self.descendants(span) if (m := _RUNTIME.search(_url(d)))), "?")
            return f"A2A → {target}"
        if name in ("GET", "POST") and "agent-card" in _url(span):
            m = _RUNTIME.search(_url(span))
            return f"GET agent-card ({m.group(1) if m else '?'})"
        if name == "POST" and "gateway" in _url(span):
            return "passerelle (MCP)"
        if name.endswith("RetrieveMemoryRecords"):
            return "memory.retrieve"
        if name.endswith("CreateEvent"):
            return "memory.store"
        parent = self.spans.get(span.get("parentSpanId"))
        if parent is not None and _service(parent) != svc:
            return None                       # entrée HTTP de l'agent appelé : ses étapes remontent sous « A2A → … »
        if name == "POST /invocations":
            return f"{name} ({svc})" if svc else name
        if name in ("GET", "POST"):
            return None                       # requête HTTP interne (déjà portée par son parent A2A)
        return name[:44]

    def rows(self, span: dict | None = None, depth: int = 0) -> list[tuple[int, str, dict]]:
        out: list[tuple[int, str, dict]] = []
        kids = self.children.get(span["spanId"] if span else None, [])
        for c in kids:
            lab = self.label(c)
            if lab is None:
                out += self.rows(c, depth)
                continue
            if out and out[-1][1] == lab and out[-1][0] == depth and lab == "memory.retrieve":
                prev = out[-1][2]          # appels mémoire successifs : une seule ligne, durées cumulées
                merged = {**prev, "durationNano": int(prev.get("durationNano") or 0) + int(c.get("durationNano") or 0)}
                out[-1] = (depth, lab, merged)
                continue
            out.append((depth, lab, c))
            out += self.rows(c, depth + 1)
        return out


def _is_last(rows: list[tuple[int, str, dict]], i: int) -> bool:
    """Dernier enfant de son parent : aucune ligne de même niveau avant de remonter d'un niveau."""
    depth = rows[i][0]
    for d, _, _ in rows[i + 1:]:
        if d < depth:
            return True
        if d == depth:
            return False
    return True


def _annotate(rows: list[tuple[int, str, dict]], decisions: list[tuple[float, str, str]]) -> list[tuple[int, str, dict]]:
    """Chats d'agent : « (décision) » avant un outil, « (réponse) » pour le dernier ; outils : décision de Policy."""
    out = list(rows)
    chats = [i for i, (d, lab, _) in enumerate(out) if lab.startswith("chat ") and d >= 2]
    for n, i in enumerate(chats):
        d, lab, sp = out[i]
        out[i] = (d, lab + (" (réponse)" if n == len(chats) - 1 else " (décision)"), sp)
    for i, (d, lab, sp) in enumerate(out):
        if lab.startswith("tool ") and "(gateway" in lab:
            start = int(sp.get("startTimeUnixNano") or 0) / 1e9
            end = start + int(sp.get("durationNano") or 0) / 1e9
            tool = lab.split()[1]
            hit = next((dec for ts, t, dec in decisions if t == tool and start - 1 <= ts <= end + 1), None)
            if hit:
                out[i] = (d, lab + f"  policy {hit.lower()}", sp)
    return out


def _render(rows: list[tuple[int, str, dict]]) -> list[str]:
    lines = []
    for i, (depth, lab, s) in enumerate(rows):
        branch = ("└ " if _is_last(rows, i) else "├ ") if depth else ""
        prefix = "│  " * max(depth - 1, 0) + branch
        entree, sortie = _span_tokens(s.get("attributes") or {})
        tok = f"entree {entree:,} · sortie {sortie:,}".replace(",", " ") if entree is not None else ""
        ms = f"{int(s.get('durationNano') or 0) / 1e6:,.0f} ms".replace(",", " ")
        lines.append(f"{(prefix + lab)[:52]:<52} {tok:<26} {ms:>10}")
    return lines


def _agent_spans(spans: list[dict]) -> list[dict]:
    """Spans de l'agent appelé en A2A, quand ils ne sont pas dans la même trace (contexte non propagé par AgentCore) :
    on prend, dans le groupe du runtime appelé, la trace qui démarre pendant l'appel, rattachée sous l'appel A2A."""
    tree, extra = _Tree(spans), []
    for s in spans:
        if "send_message" not in s.get("name", ""):
            continue
        if any(_service(d) not in ("orchestrator", "") for d in tree.descendants(s)):
            continue                                            # contexte propagé : spans déjà dans la trace
        target = next((m.group(1) for d in tree.descendants(s) if (m := _RUNTIME.search(_url(d)))), None)
        if not target:
            continue
        try:
            group = f"/aws/bedrock-agentcore/runtimes/{agentcore._resolve_arn(target).rsplit('/', 1)[-1]}-DEFAULT"
        except Exception:
            continue
        start, end = int(s["startTimeUnixNano"]), int(s["startTimeUnixNano"]) + int(s.get("durationNano") or 0)
        rows = _insights([group], "fields @message | filter ispresent(durationNano) and ispresent(traceId) "
                                  f"and startTimeUnixNano >= {start} and startTimeUnixNano <= {end} | limit 300")
        found = [json.loads(r["@message"]) for r in rows if r.get("@message", "").startswith("{")]
        ids = {x["spanId"] for x in found}
        roots = [x for x in found if x.get("parentSpanId") not in ids]
        if not roots:
            continue
        root = min(roots, key=lambda x: int(x["startTimeUnixNano"]))
        keep = [x for x in found if x["traceId"] == root["traceId"]]
        for x in keep:
            if x["spanId"] == root["spanId"]:
                x["parentSpanId"] = s["spanId"]                 # rattachement sous l'appel A2A
        extra += keep
    return extra


def traces_last(a) -> None:
    """Dernière trace de l'orchestrateur (ou les questions d'une session : SESSION=demo-obs), en arbre lisible."""
    groups = _runtime_groups()
    orch = _orchestrator_group()
    session = a.rest[0] if a.rest else ""
    if session:
        sid = session if session.startswith("shopassist-") else agentcore.session_id(session)
        found = _insights([orch], f'fields traceId, @timestamp | filter ispresent(durationNano) and attributes.session.id = "{sid}" '
                                  '| stats min(@timestamp) as debut by traceId | sort debut desc | limit 2')
        trace_ids = [r["traceId"] for r in reversed(found)]
    else:
        found = _insights([orch], 'fields traceId | filter name = "POST /invocations" | sort @timestamp desc | limit 1')
        trace_ids = [r["traceId"] for r in found][:1]
    if not trace_ids:
        say("Aucune trace trouvée (6 dernières heures). Délai d'indexation : quelques minutes.")
        return
    for tid in trace_ids:
        rows = _insights(groups, f'fields @message | filter traceId = "{tid}" and ispresent(durationNano) | limit 500')
        spans = []
        for r in rows:
            try:
                spans.append(json.loads(r["@message"]))
            except (ValueError, KeyError):
                pass
        spans += _agent_spans(spans)
        tree = _Tree(spans)
        root = next((s for s in spans if s.get("name") == "POST /invocations" and _service(s) == "orchestrator"), None)
        total = int(root.get("durationNano") or 0) / 1e9 if root else 0
        head = f"Session {session} · " if session else ""
        say(f"{head}trace {tid[:8]}… · {total:.1f} s".replace(".", ","))
        rows = [r for r in tree.rows() if int(r[2].get("durationNano") or 0) >= 10**6 or _span_tokens(r[2].get("attributes") or {})[0]]
        if root:
            start = int(int(root["startTimeUnixNano"]) / 1e6)
            rows = _annotate(rows, _gateway_decisions(start, start + int(int(root.get("durationNano") or 0) / 1e6)))
        lines = _render(rows)
        limit = 13 if len(trace_ids) > 1 else 26
        for line in lines[:limit]:
            say(line)
        if len(lines) > limit:
            say(f"… {len(lines) - limit} étape(s) de plus")
        entree = sortie = 0
        cost = 0.0
        for _, lab, sp in rows:
            e, o = _span_tokens(sp.get("attributes") or {})
            if lab.startswith("chat ") and e is not None:
                entree, sortie = entree + e, sortie + (o or 0)
                cost += _cost_eur(_model_of(sp), e, o or 0)
        if entree:
            say(f"tokens : entree {entree:,} · sortie {sortie:,} · coût estimé {cost:.4f} €".replace(",", " ").replace(".", ","))


# --- 5.5 Évaluations ----------------------------------------------------------------------------------
EVAL_NAME = f"{PREFIX}_orchestrator_eval"
EVALUATORS = ["Builtin.Helpfulness", "Builtin.Correctness", "Builtin.ToolSelectionAccuracy", "Builtin.Harmfulness"]
LABELS = {"Builtin.Helpfulness": "Utilité", "Builtin.Correctness": "Exactitude",
          "Builtin.ToolSelectionAccuracy": "Choix des outils", "Builtin.Harmfulness": "Innocuité"}


def _evaluation_role() -> str:
    """Rôle assumé par AgentCore Evaluations : lecture des spans, écriture des résultats, appel du modèle juge."""
    iam, name, acct = client("iam"), f"{PREFIX}-evaluation-role", account_id()
    trust = {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Service": "bedrock-agentcore.amazonaws.com"}, "Action": "sts:AssumeRole",
        "Condition": {"StringEquals": {"aws:SourceAccount": acct, "aws:ResourceAccount": acct},
                      "ArnLike": {"aws:SourceArn": [f"arn:aws:bedrock-agentcore:{REGION}:{acct}:evaluator/*",
                                                    f"arn:aws:bedrock-agentcore:{REGION}:{acct}:online-evaluation-config/*"]}}}]}
    try:
        arn = iam.get_role(RoleName=name)["Role"]["Arn"]
    except iam.exceptions.NoSuchEntityException:
        arn = iam.create_role(RoleName=name, AssumeRolePolicyDocument=json.dumps(trust),
                              Tags=[{"Key": "Project", "Value": PREFIX}])["Role"]["Arn"]
    iam.put_role_policy(RoleName=name, PolicyName=f"{name}-policy", PolicyDocument=json.dumps({
        "Version": "2012-10-17", "Statement": [
            {"Effect": "Allow", "Action": ["logs:DescribeLogGroups", "logs:GetQueryResults", "logs:StartQuery"],
             "Resource": "*"},
            {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
             "Resource": f"arn:aws:logs:{REGION}:{acct}:log-group:/aws/bedrock-agentcore/evaluations/*"},
            {"Effect": "Allow", "Action": ["logs:DescribeIndexPolicies", "logs:PutIndexPolicy"],
             "Resource": f"arn:aws:logs:{REGION}:{acct}:log-group:aws/spans*"},
            {"Effect": "Allow", "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
             "Resource": [f"arn:aws:bedrock:*::foundation-model/*", f"arn:aws:bedrock:*:{acct}:inference-profile/*"]}]}))
    time.sleep(10)                                                # propagation IAM
    return arn


def eval_online_create(a) -> None:
    """Évaluation en ligne de l'orchestrateur : 20 % des sessions, quatre évaluateurs intégrés."""
    pct = float((a.rest or ["20"])[0])
    ctl = client("bedrock-agentcore-control")
    found = next((c for c in ctl.list_online_evaluation_configs().get("onlineEvaluationConfigs", [])
                  if c["onlineEvaluationConfigName"] == EVAL_NAME), None)
    if found:
        save_state(EVAL_CONFIG_ID=found["onlineEvaluationConfigId"])
        say(f"Évaluation en ligne {EVAL_NAME} : existe déjà ({found['status']}, {found.get('executionStatus')})")
        return
    known = {e["evaluatorId"] for e in ctl.list_evaluators().get("evaluators", [])}
    evaluators = [e for e in EVALUATORS if e in known]
    role = _evaluation_role()
    runtime = agentcore._resolve_arn("orchestrator").rsplit("/", 1)[-1].rsplit("-", 1)[0]   # shopassist_default_orchestrator
    groups = [g for g in ("aws/spans", _orchestrator_group())
              if client("logs").describe_log_groups(logGroupNamePrefix=g).get("logGroups")]
    r = ctl.create_online_evaluation_config(
        onlineEvaluationConfigName=EVAL_NAME, description="Qualité des réponses de l'orchestrateur ShopAssist",
        rule={"samplingConfig": {"samplingPercentage": pct}, "sessionConfig": {"sessionTimeoutMinutes": 15}},
        dataSourceConfig={"cloudWatchLogs": {"logGroupNames": groups, "serviceNames": [f"{runtime}.DEFAULT"]}},
        evaluators=[{"evaluatorId": e} for e in evaluators], evaluationExecutionRoleArn=role,
        enableOnCreate=True, tags={"Project": PREFIX})
    save_state(EVAL_CONFIG_ID=r["onlineEvaluationConfigId"])
    say(f"Évaluation en ligne {EVAL_NAME} : {r['status']}, {pct:g} % des sessions de {runtime}")
    say("  évaluateurs : " + ", ".join(f"{LABELS[e]} ({e.split('.')[1]})" for e in evaluators))
    if "Builtin.ToolSelectionAccuracy" in evaluators:
        say("  Choix des outils : noté par appel d'outil (span execute_tool ask_<agent>_agent)")
    say(f"  résultats : /aws/bedrock-agentcore/evaluations/results/<config> (fin de session + 15 min)")
    say("Coût : appels du modèle juge (facturés au token) sur les sessions échantillonnées")


def _results(config_id: str, hours: float = 24) -> list[dict]:
    group = f"/aws/bedrock-agentcore/evaluations/results/{config_id}"
    rows = _insights([group], "fields @message | sort @timestamp desc | limit 1000", hours=hours)
    out = []
    for row in rows:
        try:
            rec = dict(_flatten(json.loads(row["@message"])))
        except (ValueError, KeyError):
            continue
        get = lambda *keys: next((v for k, v in rec.items() for key in keys if k.endswith(key) and v not in (None, "")), None)
        score = get("evaluation.score.value", "score.value", ".value")
        try:
            score = float(score)
        except (TypeError, ValueError):
            continue
        out.append({"evaluator": str(get("evaluation.name", "evaluator.name", "evaluatorId") or "?"), "score": score,
                    "label": get("evaluation.score.label", "score.label", ".label"),
                    "explanation": get("evaluation.explanation", "explanation", "evaluation.reasoning"),
                    "session": get("session.id", "sessionId"), "trace": get("trace.id", "traceId")})
    return out


def eval_results(_a) -> None:
    """Moyenne par évaluateur sur 24 h, et la pire session avec l'explication du juge."""
    results = _results(need("EVAL_CONFIG_ID", "aws-eval-online-create"))
    if not results:
        say("Aucun résultat pour l'instant : les sessions sont évaluées 15 min après leur dernier échange")
        return
    say(f"Évaluations en ligne (24 h) : {len(results)} résultats, {len({r['session'] for r in results})} sessions")
    by: dict[str, list[float]] = {}
    for r in results:
        by.setdefault(r["evaluator"], []).append(r["score"])
    for name, scores in sorted(by.items()):
        label = next((v for k, v in LABELS.items() if k.split(".")[-1].lower() in name.lower().replace(" ", "")), name)
        say(f"  {label:<18} {sum(scores) / len(scores):.2f}  ({len(scores)} évaluations)".replace(".", ",", 1))
    worst = min(results, key=lambda r: r["score"])
    say(f"Pire résultat : {worst['evaluator']} = {worst['score']:.2f}".replace(".", ",") + (f" ({worst['label']})" if worst["label"] else ""))
    say(f"  session : {worst['session']}")
    if worst["explanation"]:
        text = " ".join(str(worst["explanation"]).split())
        for i in range(0, min(len(text), 400), 100):
            say(f"  {text[i:i + 100]}")
    say("Détail : make aws-eval-ondemand SESSION=<session>")


def eval_ondemand(a) -> None:
    """Évaluation à la demande d'une session (identifiant de session AgentCore, ou thread_id de l'API)."""
    if not a.rest:
        raise SystemExit("SESSION=… requis (identifiant affiché par make aws-eval-results, ou thread_id)")
    session = a.rest[0] if a.rest[0].startswith("shopassist-") else agentcore.session_id(a.rest[0])
    groups = ["aws/spans", _orchestrator_group()]
    rows = _insights(groups, "fields @timestamp, @message | filter ispresent(scope.name) and ispresent(attributes.session.id) "
                             f'| filter attributes.session.id = "{session}" | sort @timestamp asc', hours=48)
    spans = [json.loads(r["@message"]) for r in rows if r.get("@message", "").startswith("{")]
    if not spans:
        say(f"Aucun span pour la session {session[:24]}… (48 dernières heures)")
        return
    say(f"Session {session[:24]}… : {len(spans)} spans, {len({s.get('traceId') for s in spans})} trace(s)")
    data = client("bedrock-agentcore")
    for evaluator in EVALUATORS:
        try:
            res = data.evaluate(evaluatorId=evaluator, evaluationInput={"sessionSpans": spans})["evaluationResults"]
        except ClientError as exc:
            say(f"  {LABELS[evaluator]:<18} erreur : {exc.response['Error'].get('Message', '')[:80]}")
            continue
        if not res:                      # évaluateur de niveau TOOL_CALL sans span execute_tool dans la session
            say(f"  {LABELS[evaluator]:<18} —  aucun appel d'outil dans la session")
        for r in res[:2]:
            if r.get("errorCode"):
                say(f"  {LABELS[evaluator]:<18} {r['errorCode']} : {str(r.get('errorMessage'))[:70]}")
                continue
            value = f"{r['value']:.2f}".replace(".", ",") if r.get("value") is not None else "—"
            say(f"  {LABELS[evaluator]:<18} {value}  {r.get('label') or ''}")
            if r.get("explanation"):
                say(f"      {' '.join(r['explanation'].split())[:150]}")


# --- 5.6 Terraform : images, état local, Console, base de connaissances --------------------------------
TF_DIR = ROOT / "infra" / "envs" / "aws"


def _tf_outputs() -> dict:
    import subprocess
    r = subprocess.run(["terraform", f"-chdir={TF_DIR}", "output", "-json"], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("terraform output impossible : lancer terraform init dans infra/envs/aws")
    return {k: v["value"] for k, v in json.loads(r.stdout or "{}").items()}


def _set_env(key: str, value: str) -> None:
    text = ENV.read_text() if ENV.exists() else ""
    if re.search(rf"^{key}=", text, re.M):
        text = re.sub(rf"^{key}=.*$", f"{key}={value}", text, flags=re.M)
    else:
        text = text.rstrip("\n") + f"\n{key}={value}\n"
    ENV.write_text(text)
    ENV.chmod(0o600)


def tf_images(_a) -> None:
    """Images arm64 construites dans CodeBuild à partir du dernier commit ; étiquette = commit."""
    import subprocess
    out = _tf_outputs()
    bucket, project = out.get("images_bucket"), out.get("images_project")
    if not bucket or not project:
        raise SystemExit("Projet de construction absent : terraform apply -target=module.images")
    tag = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True).stdout.strip()
    if subprocess.run(["git", "-C", str(ROOT), "diff", "--quiet", "HEAD", "--", ".", ":!agentcore/agentcore.json"]).returncode:
        say("Attention : modifications non commitées, non incluses (l'archive part du dernier commit)")
    archive = subprocess.run(["git", "-C", str(ROOT), "archive", "--format=zip", "HEAD"], capture_output=True, check=True).stdout
    client("s3").put_object(Bucket=bucket, Key="source.zip", Body=archive)
    say(f"Code du commit {tag} envoyé ({len(archive) // 1024} Ko)")
    cb = client("codebuild")
    build = cb.start_build(projectName=project, environmentVariablesOverride=[
        {"name": "IMAGE_TAG", "value": tag, "type": "PLAINTEXT"}])["build"]
    say(f"Construction CodeBuild lancée (arm64, 7 images) : 10 à 15 min")
    phase = None
    while True:
        b = cb.batch_get_builds(ids=[build["id"]])["builds"][0]
        if b.get("currentPhase") != phase:
            phase = b.get("currentPhase")
            say(f"  phase {phase}")
        if b["buildStatus"] != "IN_PROGRESS":
            break
        time.sleep(15)
    if b["buildStatus"] != "SUCCEEDED":
        raise SystemExit(f"Construction : {b['buildStatus']} (journaux : /aws/codebuild/{project})")
    (TF_DIR / "images.auto.tfvars").write_text(f'image_tag = "{tag}" # écrit par make aws-tf-images\n')
    minutes = (b["endTime"] - b["startTime"]).total_seconds() / 60
    say(f"Images shopassist-*:{tag} poussées en {minutes:.0f} min ; infra/envs/aws/images.auto.tfvars mis à jour")


def tf_env(_a) -> None:
    """Sorties Terraform -> .aws-manual.env (lu par les commandes make aws-*) et AGENTCORE_TARGET dans le .env."""
    out = _tf_outputs()
    if not out.get("gateway_id"):
        raise SystemExit("Environnement Terraform incomplet : terraform apply")
    save_state(COGNITO_USER_POOL_ID=out["cognito_user_pool_id"], COGNITO_CLIENT_ID=out["cognito_client_id"],
               COGNITO_AGENTS_CLIENT_ID=out["cognito_agents_client_id"], GATEWAY_ID=out["gateway_id"],
               GATEWAY_URL=out["gateway_url"], POLICY_ENGINE_ID=out["policy_engine_id"], MEMORY_ID=out["memory_id"],
               CODE_INTERPRETER_ID=out["code_interpreter_id"], EVAL_CONFIG_ID=out["evaluation_config_id"],
               API_URL=out["api_url"], FRONT_BUCKET=out["console_bucket"],
               FRONT_DISTRIBUTION_ID=out["console_distribution_id"], FRONT_URL=out["console_url"],
               ORCHESTRATOR_JWT="1", GATEWAY_CLIENT_SECRET_NAME=f"{PREFIX}/gateway-agents-client")
    _set_env("AGENTCORE_TARGET", "dev")
    say("Sorties Terraform rangées dans .aws-manual.env ; AGENTCORE_TARGET=dev dans le .env (runtimes shopassist_dev_*)")
    say(f"  API      : {out['api_url']}")
    say(f"  Console  : {out['console_url']}")
    say(f"  Passerelle : {out['gateway_url'].split('/')[2]}")


def tf_console(_a) -> None:
    """Envoie la Console construite (console/dist) dans le bucket Terraform et invalide le cache CloudFront."""
    from manual import CONTENT_TYPES
    out = _tf_outputs()
    dist_dir = ROOT / "console" / "dist"
    if not (dist_dir / "index.html").exists():
        raise SystemExit("Console non construite : cd console && npm ci && npm run build")
    # Backend AWS et annuaire Cognito : la Console connecte le client de démo (jeton JWT, module 5.1)
    (dist_dir / "config.json").write_text(json.dumps({"backends": {"aws": out["api_url"]},
                                                      "cognito": {"region": REGION, "clientId": out["cognito_client_id"]}}))
    s3 = client("s3")
    files = [f for f in dist_dir.rglob("*") if f.is_file()]
    for f in files:
        key = f.relative_to(dist_dir).as_posix()
        s3.upload_file(str(f), out["console_bucket"], key, ExtraArgs={
            "ContentType": CONTENT_TYPES.get(f.suffix, "application/octet-stream"),
            "CacheControl": "no-cache" if key in ("index.html", "config.json") else "public, max-age=31536000"})
    import boto3
    boto3.client("cloudfront").create_invalidation(DistributionId=out["console_distribution_id"], InvalidationBatch={
        "Paths": {"Quantity": 1, "Items": ["/*"]}, "CallerReference": str(int(time.time()))})
    say(f"Console envoyée ({len(files)} fichiers), cache CloudFront invalidé : {out['console_url']}")


def kb_sync(_a) -> None:
    """Ingestion des documents de la boutique dans la base de connaissances (après l'apply)."""
    out = _tf_outputs()
    agent = client("bedrock-agent")
    kb, ds = out["knowledge_base_id"], out["knowledge_data_source_id"]
    job = agent.start_ingestion_job(knowledgeBaseId=kb, dataSourceId=ds)["ingestionJob"]
    say("Ingestion lancée (découpage hiérarchique, embeddings Titan v2, index S3 Vectors)")
    while True:
        j = agent.get_ingestion_job(knowledgeBaseId=kb, dataSourceId=ds, ingestionJobId=job["ingestionJobId"])["ingestionJob"]
        if j["status"] in ("COMPLETE", "FAILED", "STOPPED"):
            break
        time.sleep(5)
    st = j.get("statistics", {})
    say(f"Ingestion : {j['status']}, {st.get('numberOfNewDocumentsIndexed', 0)} documents indexés, "
        f"{st.get('numberOfDocumentsFailed', 0)} en échec")


# --- 5.7 Coûts ----------------------------------------------------------------------------------------
def costs(a) -> None:
    """Coût par service depuis le 18/11 (Cost Explorer), filtré sur l'étiquette Project=shopassist."""
    import datetime as dt
    start = (a.rest or ["2026-11-18"])[0]
    end = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    ce = client("ce")
    try:
        tag = ce.list_cost_allocation_tags(TagKeys=["Project"]).get("CostAllocationTags", [])
        if not tag or tag[0].get("Status") != "Active":
            say("Étiquette Project non activée pour la facturation (Billing > Cost allocation tags) : filtre vide")
    except ClientError:
        pass
    rate = 0.86      # USD -> EUR, même taux que config/prices.yaml
    for label, flt in (("Project=shopassist", {"Tags": {"Key": "Project", "Values": [PREFIX]}}), ("tout le compte", None)):
        kw = {"Filter": flt} if flt else {}
        r = ce.get_cost_and_usage(TimePeriod={"Start": start, "End": end}, Granularity="MONTHLY",
                                  Metrics=["UnblendedCost"], GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}], **kw)
        totals: dict[str, float] = {}
        for period in r["ResultsByTime"]:
            for g in period["Groups"]:
                totals[g["Keys"][0]] = totals.get(g["Keys"][0], 0) + float(g["Metrics"]["UnblendedCost"]["Amount"])
        total = sum(totals.values())
        fr = lambda v: f"{v:.2f}".replace(".", ",")
        say(f"Coûts du {dt.date.fromisoformat(start):%d/%m} au {dt.date.today():%d/%m} ({label}) : "
            f"{fr(total * rate)} € ({fr(total)} $)")
        for service, usd in sorted(totals.items(), key=lambda kv: -kv[1])[:7]:
            if usd >= 0.005:
                say(f"  {service[:44]:<44} {usd * rate:>7.2f} €".replace(".", ","))
    say("Cost Explorer : données mises à jour toutes les 24 h environ ; chaque requête API coûte 0,01 $")


# --- Entrée ------------------------------------------------------------------------------------------
COMMANDS = {
    "tf-images": tf_images, "tf-env": tf_env, "tf-console": tf_console, "kb-sync": kb_sync, "costs": costs,
    "eval-online-create": eval_online_create, "eval-results": eval_results, "eval-ondemand": eval_ondemand,
    "transaction-search": transaction_search, "traces-last": traces_last,
    "iam-show": iam_show,
    "users-create": users_create, "token": token, "cognito-info": cognito_info,
    "orchestrator-jwt": orchestrator_jwt, "invoke-raw": invoke_raw, "identity-list": identity_list,
    "policy-create": policy_create, "policy-attach": policy_attach, "policy-decisions": policy_decisions,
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
