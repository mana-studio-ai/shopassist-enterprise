"""Version manuelle AWS du module 4 (méthode hybride) : une sous-commande par étape filmée, appelée par `make aws-*`.

Règles : sortie courte (jamais d'ARN complet, de numéro de compte, d'e-mail, de jeton ni de secret), commandes non
interactives et relançables (une ressource qui existe déjà est réutilisée), identifiants des ressources créées rangés
dans `.aws-manual.env` (non versionné), relu par les étapes suivantes et par `make aws-destroy-manual`.

    python3 scripts/aws/manual.py gateway-create
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import secrets
import sys
import time
import zipfile
from pathlib import Path

import boto3
import httpx

ROOT = Path(__file__).parents[2]
STATE = ROOT / ".aws-manual.env"
REGION = os.getenv("AWS_REGION", "eu-central-1")
PREFIX = "shopassist"
sys.path.insert(0, str(ROOT / "core" / "domain"))
from shopassist_domain import agentcore  # noqa: E402

_ARN = re.compile(r"arn:aws[a-z-]*:[a-z0-9-]+:[a-z0-9-]*:\d{12}:[^\s\"',]+")
_ACCOUNT = re.compile(r"\d{12}")


# --- Affichage et état local -------------------------------------------------------------------------
def say(text: str = "") -> None:
    """Une ligne de sortie, sans ARN ni numéro de compte."""
    print(_ACCOUNT.sub("…", _ARN.sub(lambda m: m.group().rsplit(":", 1)[-1].rsplit("/", 1)[-1], text)), flush=True)


def load_state() -> dict[str, str]:
    if not STATE.exists():
        return {}
    return dict(line.split("=", 1) for line in STATE.read_text().splitlines() if "=" in line and not line.startswith("#"))


def save_state(**values: str) -> None:
    state = {**load_state(), **{k: str(v) for k, v in values.items() if v is not None}}
    STATE.write_text("# Ressources de la version manuelle AWS (module 4), créées par make aws-* ; ne pas versionner.\n"
                     + "".join(f"{k}={v}\n" for k, v in sorted(state.items())))
    STATE.chmod(0o600)


def need(key: str, step: str) -> str:
    value = load_state().get(key)
    if not value:
        raise SystemExit(f"{key} absent de .aws-manual.env : lancer d'abord make {step}")
    return value


def env_secret(name: str, length: int = 32) -> str:
    """Valeur secrète du .env ; créée (aléatoire) si elle manque. Jamais affichée."""
    env = ROOT / ".env"
    text = env.read_text() if env.exists() else ""
    m = re.search(rf"^{name}=(.+)$", text, re.M)
    if m:
        return m.group(1).strip()
    value = secrets.token_urlsafe(length)
    env.write_text(text.rstrip("\n") + f"\n{name}={value}\n")
    env.chmod(0o600)
    return value


def client(service: str):
    return boto3.client(service, region_name=REGION)


def account_id() -> str:
    return client("sts").get_caller_identity()["Account"]


def wait_for(get, ready=("READY", "ACTIVE"), failed=("FAILED", "CREATE_FAILED", "UPDATE_FAILED"), timeout=600, what=""):
    start = time.time()
    while True:
        status = get()
        if status in ready:
            return status
        if status in failed or time.time() - start > timeout:
            raise SystemExit(f"{what} : état {status}")
        time.sleep(5)


# --- IAM ----------------------------------------------------------------------------------------------
def ensure_role(name: str, service: str, policy: dict | None = None, managed: list[str] | None = None) -> str:
    iam = client("iam")
    trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": service},
                                                      "Action": "sts:AssumeRole"}]}
    try:
        arn = iam.get_role(RoleName=name)["Role"]["Arn"]
    except iam.exceptions.NoSuchEntityException:
        arn = iam.create_role(RoleName=name, AssumeRolePolicyDocument=json.dumps(trust),
                              Tags=[{"Key": "Project", "Value": PREFIX}])["Role"]["Arn"]
        time.sleep(10)                                           # propagation IAM avant la première utilisation
    if policy:
        iam.put_role_policy(RoleName=name, PolicyName=f"{name}-policy", PolicyDocument=json.dumps(policy))
    for m in managed or []:
        iam.attach_role_policy(RoleName=name, PolicyArn=m)
    return arn


# --- 4.6 Gateway : Cognito, passerelle, cibles --------------------------------------------------------
def cognito_setup() -> dict[str, str]:
    """Annuaire Cognito des clients, avec un client « console » (mot de passe) et un client « agents » (M2M)."""
    idp, state = client("cognito-idp"), load_state()
    pool_id = state.get("COGNITO_USER_POOL_ID")
    if not pool_id:
        pools = [p for p in idp.list_user_pools(MaxResults=60)["UserPools"] if p["Name"] == f"{PREFIX}-customers"]
        pool_id = pools[0]["Id"] if pools else idp.create_user_pool(
            PoolName=f"{PREFIX}-customers", UserPoolTags={"Project": PREFIX})["UserPool"]["Id"]
    domain = state.get("COGNITO_DOMAIN") or f"{PREFIX}-{secrets.token_hex(3)}"
    if not idp.describe_user_pool(UserPoolId=pool_id)["UserPool"].get("Domain"):
        idp.create_user_pool_domain(Domain=domain, UserPoolId=pool_id)
    else:
        domain = idp.describe_user_pool(UserPoolId=pool_id)["UserPool"]["Domain"]
    try:
        idp.describe_resource_server(UserPoolId=pool_id, Identifier=f"{PREFIX}-gateway")
    except idp.exceptions.ResourceNotFoundException:
        idp.create_resource_server(UserPoolId=pool_id, Identifier=f"{PREFIX}-gateway", Name="Passerelle outils ShopAssist",
                                   Scopes=[{"ScopeName": "tools", "ScopeDescription": "Appel des outils"}])
    clients = {c["ClientName"]: c["ClientId"] for c in idp.list_user_pool_clients(UserPoolId=pool_id, MaxResults=60)["UserPoolClients"]}
    if "console" not in clients:
        clients["console"] = idp.create_user_pool_client(
            UserPoolId=pool_id, ClientName="console",
            ExplicitAuthFlows=["ALLOW_USER_PASSWORD_AUTH", "ALLOW_USER_SRP_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"])["UserPoolClient"]["ClientId"]
    if "agents" not in clients:
        clients["agents"] = idp.create_user_pool_client(
            UserPoolId=pool_id, ClientName="agents", GenerateSecret=True, AllowedOAuthFlows=["client_credentials"],
            AllowedOAuthScopes=[f"{PREFIX}-gateway/tools"], AllowedOAuthFlowsUserPoolClient=True)["UserPoolClient"]["ClientId"]
    # Secret du client « agents » : dans Secrets Manager, lu par l'agent Commandes ; jamais affiché ni écrit sur disque.
    secret = idp.describe_user_pool_client(UserPoolId=pool_id, ClientId=clients["agents"])["UserPoolClient"]["ClientSecret"]
    value = json.dumps({"client_id": clients["agents"], "client_secret": secret, "scope": f"{PREFIX}-gateway/tools",
                        "token_url": f"https://{domain}.auth.{REGION}.amazoncognito.com/oauth2/token"})
    sm, name = client("secretsmanager"), f"{PREFIX}/gateway-agents-client"
    try:
        sm.put_secret_value(SecretId=name, SecretString=value)
    except sm.exceptions.ResourceNotFoundException:
        sm.create_secret(Name=name, SecretString=value, Tags=[{"Key": "Project", "Value": PREFIX}])
    save_state(COGNITO_USER_POOL_ID=pool_id, COGNITO_DOMAIN=domain, COGNITO_CLIENT_ID=clients["console"],
               COGNITO_AGENTS_CLIENT_ID=clients["agents"], GATEWAY_CLIENT_SECRET_NAME=name)
    return {"pool": pool_id, "console": clients["console"], "agents": clients["agents"]}


def gateway_create(_a) -> None:
    ids = cognito_setup()
    say(f"Annuaire Cognito {PREFIX}-customers : clients « console » et « agents » (secret dans Secrets Manager)")
    role = ensure_role(f"{PREFIX}-gateway-role", "bedrock-agentcore.amazonaws.com", policy={
        "Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": ["bedrock-agentcore:InvokeAgentRuntime"],
                                                "Resource": [f"arn:aws:bedrock-agentcore:{REGION}:*:runtime/{PREFIX}_*"]}]})
    ctl = client("bedrock-agentcore-control")
    gw = next((g for g in ctl.list_gateways()["items"] if g["name"] == f"{PREFIX}-gateway"), None)
    if gw is None:
        discovery = f"https://cognito-idp.{REGION}.amazonaws.com/{ids['pool']}/.well-known/openid-configuration"
        gw = ctl.create_gateway(
            name=f"{PREFIX}-gateway", description="Outils ShopAssist : serveur MCP Commandes et API transporteur",
            roleArn=role, protocolType="MCP", protocolConfiguration={"mcp": {"searchType": "SEMANTIC"}},
            authorizerType="CUSTOM_JWT", authorizerConfiguration={"customJWTAuthorizer": {
                "discoveryUrl": discovery, "allowedClients": [ids["console"], ids["agents"]]}})
    gid = gw["gatewayId"]
    status = wait_for(lambda: ctl.get_gateway(gatewayIdentifier=gid)["status"], what="Passerelle")
    url = ctl.get_gateway(gatewayIdentifier=gid)["gatewayUrl"]
    save_state(GATEWAY_ID=gid, GATEWAY_URL=url)
    say(f"Passerelle {PREFIX}-gateway : {status}, recherche sémantique activée, entrée par jeton Cognito")
    say(f"URL MCP : https://{gid[:12]}….gateway.bedrock-agentcore.{REGION}.amazonaws.com/mcp")


def upsert_target(gid: str, name: str, **spec) -> str:
    ctl = client("bedrock-agentcore-control")
    existing = next((t for t in ctl.list_gateway_targets(gatewayIdentifier=gid)["items"] if t["name"] == name), None)
    if existing:
        tid = existing["targetId"]
        ctl.update_gateway_target(gatewayIdentifier=gid, targetId=tid, name=name, **spec)
    else:
        tid = ctl.create_gateway_target(gatewayIdentifier=gid, name=name, **spec)["targetId"]
    return wait_for(lambda: ctl.get_gateway_target(gatewayIdentifier=gid, targetId=tid)["status"], what=f"Cible {name}")


def gateway_target_mcp(_a) -> None:
    gid = need("GATEWAY_ID", "aws-gateway-create")
    os.environ["AWS_REGION"] = REGION
    endpoint = agentcore.resolve("agentcore://mcp_orders", mcp=True)
    status = upsert_target(
        gid, "orders-tools", description="Serveur MCP Commandes (runtime mcp_orders)",
        targetConfiguration={"mcp": {"mcpServer": {"endpoint": endpoint}}},
        credentialProviderConfigurations=[{"credentialProviderType": "GATEWAY_IAM_ROLE", "credentialProvider": {
            "iamCredentialProvider": {"service": "bedrock-agentcore", "region": REGION}}}],
        # Identité du client : transmise au serveur MCP (mode strict)
        metadataConfiguration={"allowedRequestHeaders": [agentcore.AGENTCORE_CUSTOMER_HEADER]})
    say(f"Cible orders-tools : {status} (runtime mcp_orders, sortie signée par le rôle de la passerelle)")


CARRIER_MOCK = '''import json, os
EVENTS = {"6A12345678901": ["2026-09-21 Pris en charge", "2026-09-22 En transit", "2026-09-23 Livré"],
          "XY987654321FR": ["2026-10-06 Pris en charge", "2026-10-07 En transit", "2026-10-08 En cours de livraison"]}
def handler(event, _ctx):
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    if headers.get("x-api-key") != os.environ["CARRIER_API_KEY"]:
        return {"statusCode": 401, "body": json.dumps({"message": "clé d'API invalide"})}
    tracking = event.get("rawPath", "").rstrip("/").rsplit("/", 1)[-1]
    if tracking not in EVENTS:
        return {"statusCode": 404, "body": json.dumps({"message": "colis inconnu"})}
    return {"statusCode": 200, "headers": {"content-type": "application/json"},
            "body": json.dumps({"tracking": tracking, "carrier": "Transporteur de démonstration", "events": EVENTS[tracking]},
                               ensure_ascii=False)}
'''


def carrier_mock(_a) -> None:
    """API transporteur de démonstration (Lambda + URL de fonction), protégée par la clé d'API du .env."""
    lam, name = client("lambda"), f"{PREFIX}-carrier-mock"
    key = env_secret("CARRIER_API_KEY")
    role = ensure_role(f"{name}-role", "lambda.amazonaws.com",
                       managed=["arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("app.py", CARRIER_MOCK)
    try:
        lam.update_function_code(FunctionName=name, ZipFile=buf.getvalue())
        lam.get_waiter("function_updated_v2").wait(FunctionName=name)
        lam.update_function_configuration(FunctionName=name, Environment={"Variables": {"CARRIER_API_KEY": key}})
    except lam.exceptions.ResourceNotFoundException:
        lam.create_function(FunctionName=name, Runtime="python3.12", Role=role, Handler="app.handler",
                            Code={"ZipFile": buf.getvalue()}, Timeout=10, MemorySize=128,
                            Environment={"Variables": {"CARRIER_API_KEY": key}}, Tags={"Project": PREFIX})
    lam.get_waiter("function_active_v2").wait(FunctionName=name)
    try:
        url = lam.get_function_url_config(FunctionName=name)["FunctionUrl"]
    except lam.exceptions.ResourceNotFoundException:
        url = lam.create_function_url_config(FunctionName=name, AuthType="NONE")["FunctionUrl"]
        lam.add_permission(FunctionName=name, StatementId="url-publique", Action="lambda:InvokeFunctionUrl",
                           Principal="*", FunctionUrlAuthType="NONE")
        lam.add_permission(FunctionName=name, StatementId="url-publique-invoke", Action="lambda:InvokeFunction",
                           Principal="*", InvokedViaFunctionUrl=True)
    save_state(CARRIER_MOCK_URL=url.rstrip("/"))
    say(f"API transporteur de démonstration : Lambda {name}, protégée par la clé CARRIER_API_KEY du .env")


def gateway_target_carrier(_a) -> None:
    gid = need("GATEWAY_ID", "aws-gateway-create")
    base = need("CARRIER_MOCK_URL", "aws-carrier-mock")
    ctl, provider = client("bedrock-agentcore-control"), "carrier-api-key"
    key = env_secret("CARRIER_API_KEY")
    known = {p["name"]: p["credentialProviderArn"] for p in ctl.list_api_key_credential_providers()["credentialProviders"]}
    if provider in known:
        arn = ctl.update_api_key_credential_provider(name=provider, apiKey=key)["credentialProviderArn"]
    else:
        arn = ctl.create_api_key_credential_provider(name=provider, apiKey=key)["credentialProviderArn"]
    spec = (ROOT / "mcp-servers" / "carrier" / "openapi.yaml").read_text()
    spec = re.sub(r'servers: \[\{ url: "[^"]+" \}\]', f'servers: [{{ url: "{base}" }}]', spec)
    status = upsert_target(
        gid, "carrier-api", description="API du transporteur (OpenAPI)",
        targetConfiguration={"mcp": {"openApiSchema": {"inlinePayload": spec}}},
        credentialProviderConfigurations=[{"credentialProviderType": "API_KEY", "credentialProvider": {
            "apiKeyCredentialProvider": {"providerArn": arn, "credentialLocation": "HEADER",
                                         "credentialParameterName": "x-api-key"}}}])
    say(f"Fournisseur d'identifiants {provider} : clé d'API prise dans .env (non affichée)")
    say(f"Cible carrier-api : {status} (OpenAPI mcp-servers/carrier/openapi.yaml)")


def gateway_token() -> str:
    secret = json.loads(client("secretsmanager").get_secret_value(SecretId=need("GATEWAY_CLIENT_SECRET_NAME", "aws-gateway-create"))["SecretString"])
    r = httpx.post(secret["token_url"], data={"grant_type": "client_credentials", "scope": secret["scope"]},
                   auth=(secret["client_id"], secret["client_secret"]), timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


def gateway_tools(_a) -> None:
    url = need("GATEWAY_URL", "aws-gateway-create")
    say("Jeton Cognito obtenu (client « agents », non affiché)")
    headers = {"Authorization": f"Bearer {gateway_token()}", "Accept": "application/json, text/event-stream"}
    r = httpx.post(url, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, timeout=60)
    r.raise_for_status()
    body = r.text
    data = json.loads(body[body.index("{"):]) if not body.lstrip().startswith("{") else r.json()
    tools = data.get("result", {}).get("tools", [])
    say(f"tools/list : {len(tools)} outils")
    for t in tools:
        say(f"  {t['name']:<44} {(t.get('description') or '').splitlines()[0][:50] if t.get('description') else ''}")


# --- 4.7 Memory ----------------------------------------------------------------------------------------
MEMORY_NAME = f"{PREFIX}_memory"


def memory_create(_a) -> None:
    ctl = client("bedrock-agentcore-control")
    mem = next((m for m in ctl.list_memories(maxResults=100)["memories"] if m["id"].startswith(MEMORY_NAME + "-")), None)
    if mem is None:
        mem = ctl.create_memory(
            name=MEMORY_NAME, description="Mémoire des conversations ShopAssist (préférences, faits, résumés)",
            eventExpiryDuration=30, memoryStrategies=[
                {"summaryMemoryStrategy": {"name": "summary", "namespaces": ["/customers/{actorId}/sessions/{sessionId}"]}},
                {"userPreferenceMemoryStrategy": {"name": "preferences", "namespaces": ["/customers/{actorId}/preferences"]}},
                {"semanticMemoryStrategy": {"name": "semantic", "namespaces": ["/customers/{actorId}/facts"]}}])["memory"]
    mid = mem["id"]
    status = wait_for(lambda: ctl.get_memory(memoryId=mid)["memory"]["status"], ready=("ACTIVE",), timeout=900,
                      what="Mémoire")
    save_state(MEMORY_ID=mid)
    say(f"Mémoire {MEMORY_NAME} : {status}, événements conservés 30 jours")
    say("Stratégies : Summarization (par session), User preferences, Semantic (par client)")


def memory_records(a) -> None:
    """Souvenirs extraits pour un client (préférences et faits) : ce que l'orchestrateur relira au prochain tour."""
    mid, customer = need("MEMORY_ID", "aws-memory-create"), (a.rest or ["C001"])[0]
    data = client("bedrock-agentcore")
    for label, ns in (("Préférences", "preferences"), ("Faits", "facts")):
        recs = data.list_memory_records(memoryId=mid, namespace=f"/customers/{customer}/{ns}", maxResults=5)
        items = recs.get("memoryRecordSummaries", [])
        say(f"{label} de {customer} : {len(items)}")
        for r in items:
            say(f"  - {(r.get('content') or {}).get('text', '')[:90]}")


# --- 4.8 Code Interpreter ------------------------------------------------------------------------------
def code_interpreter_create(_a) -> None:
    ctl, name = client("bedrock-agentcore-control"), f"{PREFIX}_analyst"
    ci = next((c for c in ctl.list_code_interpreters(type="CUSTOM")["codeInterpreterSummaries"] if c["name"] == name), None)
    if ci is None:
        ci = ctl.create_code_interpreter(name=name, description="Bac à sable de l'agent Analyste (sans réseau)",
                                         networkConfiguration={"networkMode": "SANDBOX"})
    cid = ci["codeInterpreterId"]
    status = wait_for(lambda: ctl.get_code_interpreter(codeInterpreterId=cid)["status"], what="Code Interpreter")
    save_state(CODE_INTERPRETER_ID=cid)
    say(f"Code Interpreter {name} : {status}, mode réseau SANDBOX (aucun accès Internet)")


# --- 4.9 API sur ECS Express Mode ----------------------------------------------------------------------
def api_create(a) -> None:
    """Service ECS Express (Fargate x86, 0,5 vCPU / 1 Go, 1 tâche) avec ALB HTTPS ; coût continu : make aws-pause."""
    tag = (a.rest or ["1"])[0]
    image = f"{account_id()}.dkr.ecr.{REGION}.amazonaws.com/{PREFIX}-api:{tag}"
    execution = ensure_role(f"{PREFIX}-api-execution", "ecs-tasks.amazonaws.com",
                            managed=["arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"])
    task = ensure_role(f"{PREFIX}-api-task", "ecs-tasks.amazonaws.com", policy={"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["bedrock-agentcore:InvokeAgentRuntime"],
         "Resource": [f"arn:aws:bedrock-agentcore:{REGION}:*:runtime/{PREFIX}_*"]},
        {"Effect": "Allow", "Action": ["bedrock-agentcore:ListAgentRuntimes"], "Resource": "*"}]})
    infra = ensure_role(f"{PREFIX}-api-infrastructure", "ecs.amazonaws.com", managed=[
        "arn:aws:iam::aws:policy/service-role/AmazonECSInfrastructureRoleforExpressGatewayServices"])
    container = {"image": image, "containerPort": 8080, "environment": [
        {"name": "CLOUD", "value": "aws"}, {"name": "AWS_REGION", "value": REGION},
        # L'orchestrateur est désigné par son nom : aucun ARN dans la configuration du service
        {"name": "ORCHESTRATOR_URL", "value": "agentcore://orchestrator"},
        {"name": "CORS_ORIGINS", "value": load_state().get("FRONT_URL", "*")}]
        # Module 5.1 : orchestrateur en JWT, l'API transmet le jeton du client au lieu de signer en SigV4
        + ([{"name": "ORCHESTRATOR_AUTH", "value": "jwt"}] if load_state().get("ORCHESTRATOR_JWT") == "1" else [])}
    ecs, arn = client("ecs"), load_state().get("API_SERVICE_ARN")
    common = dict(executionRoleArn=execution, taskRoleArn=task, healthCheckPath="/health", primaryContainer=container,
                  cpu="512", memory="1024", cpuArchitecture="X86_64",
                  scalingTarget={"minTaskCount": 1, "maxTaskCount": 1})
    if arn and ecs.describe_express_gateway_service(serviceArn=arn)["service"]["status"]["statusCode"] == "ACTIVE":
        ecs.update_express_gateway_service(serviceArn=arn, **common)
        say(f"Service {PREFIX}-api : mise à jour (image {PREFIX}-api:{tag})")
    else:
        arn = ecs.create_express_gateway_service(serviceName=f"{PREFIX}-api", infrastructureRoleArn=infra,
                                                 tags=[{"key": "Project", "value": PREFIX}], **common)["service"]["serviceArn"]
        say(f"Service {PREFIX}-api : création (Fargate x86, 0,5 vCPU, 1 Go, 1 tâche, ALB HTTPS)")
    save_state(API_SERVICE_ARN=arn)
    url = api_url_of(arn, wait=True)
    say(f"API prête : {url}")
    say("Coût continu (tâche Fargate + équilibreur de charge) : make aws-pause après le tournage")


def api_url_of(arn: str, wait: bool = False) -> str:
    ecs, start = client("ecs"), time.time()
    while True:
        svc = ecs.describe_express_gateway_service(serviceArn=arn)["service"]
        paths = [p["endpoint"] for c in svc.get("activeConfigurations", []) for p in c.get("ingressPaths", []) if p.get("endpoint")]
        if paths:
            url = "https://" + paths[0].removeprefix("https://")
            if not wait:
                return url
            try:
                if httpx.get(url + "/health", timeout=10).status_code == 200:
                    save_state(API_URL=url)
                    return url
            except httpx.HTTPError:
                pass
        if not wait or time.time() - start > 900:
            raise SystemExit("API pas encore prête : relancer make aws-api-url dans quelques minutes")
        time.sleep(15)


def api_url(_a) -> None:
    url = api_url_of(need("API_SERVICE_ARN", "aws-api-create"))
    save_state(API_URL=url)
    print(url)


# --- 4.10 Front : S3 privé + CloudFront (OAC) -----------------------------------------------------------
CACHING_OPTIMIZED = "658327ea-f89d-4fab-a63d-7e88639e58f6"   # politique de cache gérée par AWS
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css",
                 ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}


def front_create(_a) -> None:
    dist_dir = ROOT / "console" / "dist"
    if not (dist_dir / "index.html").exists() or not (dist_dir / "config.json").exists():
        raise SystemExit("Console non construite : make console-build BACKEND=aws API_URL=$(make -s aws-api-url)")
    s3, cf, state = client("s3"), boto3.client("cloudfront"), load_state()
    bucket = state.get("FRONT_BUCKET") or f"{PREFIX}-console-{secrets.token_hex(3)}"
    try:
        s3.head_bucket(Bucket=bucket)
    except s3.exceptions.ClientError:
        s3.create_bucket(Bucket=bucket, CreateBucketConfiguration={"LocationConstraint": REGION})
        s3.put_public_access_block(Bucket=bucket, PublicAccessBlockConfiguration={
            "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    save_state(FRONT_BUCKET=bucket)
    say(f"Bucket privé {bucket} (accès public bloqué)")
    files = [f for f in dist_dir.rglob("*") if f.is_file()]
    for f in files:
        key = f.relative_to(dist_dir).as_posix()
        s3.upload_file(str(f), bucket, key, ExtraArgs={
            "ContentType": CONTENT_TYPES.get(f.suffix, "application/octet-stream"),
            "CacheControl": "no-cache" if key in ("index.html", "config.json") else "public, max-age=31536000"})
    say(f"Console envoyée : {len(files)} fichiers")
    oac = next((o for o in cf.list_origin_access_controls()["OriginAccessControlList"].get("Items", [])
                if o["Name"] == f"{PREFIX}-console-oac"), None)
    oac_id = oac["Id"] if oac else cf.create_origin_access_control(OriginAccessControlConfig={
        "Name": f"{PREFIX}-console-oac", "Description": "Accès de CloudFront au bucket de la Console",
        "SigningProtocol": "sigv4", "SigningBehavior": "always", "OriginAccessControlOriginType": "s3"})["OriginAccessControl"]["Id"]
    dist_id = state.get("FRONT_DISTRIBUTION_ID")
    if not dist_id:
        origin = f"{bucket}.s3.{REGION}.amazonaws.com"
        d = cf.create_distribution(DistributionConfig={
            "CallerReference": f"{PREFIX}-{int(time.time())}", "Comment": "ShopAssist Console", "Enabled": True,
            "DefaultRootObject": "index.html", "PriceClass": "PriceClass_100",
            "Origins": {"Quantity": 1, "Items": [{"Id": "console", "DomainName": origin, "OriginAccessControlId": oac_id,
                                                  "S3OriginConfig": {"OriginAccessIdentity": ""}}]},
            "DefaultCacheBehavior": {"TargetOriginId": "console", "ViewerProtocolPolicy": "redirect-to-https",
                                     "CachePolicyId": CACHING_OPTIMIZED, "Compress": True}})["Distribution"]
        dist_id, domain, dist_arn = d["Id"], d["DomainName"], d["ARN"]
        save_state(FRONT_DISTRIBUTION_ID=dist_id, FRONT_URL=f"https://{domain}")
        say("Distribution CloudFront créée, avec contrôle d'accès à l'origine (OAC)")
    else:
        d = cf.get_distribution(Id=dist_id)["Distribution"]
        domain, dist_arn = d["DomainName"], d["ARN"]
        cf.create_invalidation(DistributionId=dist_id, InvalidationBatch={
            "Paths": {"Quantity": 1, "Items": ["/*"]}, "CallerReference": str(int(time.time()))})
        say("Distribution CloudFront existante : cache invalidé")
    s3.put_bucket_policy(Bucket=bucket, Policy=json.dumps({"Version": "2012-10-17", "Statement": [{
        "Sid": "LectureParCloudFront", "Effect": "Allow", "Principal": {"Service": "cloudfront.amazonaws.com"},
        "Action": "s3:GetObject", "Resource": f"arn:aws:s3:::{bucket}/*",
        "Condition": {"StringEquals": {"AWS:SourceArn": dist_arn}}}]}))
    say("Politique du bucket : lecture réservée à cette distribution")
    say(f"Console : https://{domain} (déploiement CloudFront : 5 à 10 min la première fois)")
    say("Coût : CloudFront et S3 au volume (quelques centimes) ; make aws-pause supprime la distribution")


def front_url(_a) -> None:
    print(need("FRONT_URL", "aws-front-create"))


def pause(_a) -> None:
    """Coupe ce qui coûte en continu : le service ECS Express (et son ALB), puis la distribution CloudFront."""
    state = load_state()
    if arn := state.get("API_SERVICE_ARN"):
        try:
            client("ecs").delete_express_gateway_service(serviceArn=arn)
            say("Service ECS Express shopassist-api : suppression lancée (tâche Fargate et équilibreur de charge)")
        except Exception as exc:
            say(f"Service ECS Express : {type(exc).__name__} (déjà supprimé ?)")
        save_state(API_SERVICE_ARN="", API_URL="")
    if dist_id := state.get("FRONT_DISTRIBUTION_ID"):
        cf = boto3.client("cloudfront")
        cur = cf.get_distribution_config(Id=dist_id)
        cfg, etag = cur["DistributionConfig"], cur["ETag"]
        status = cf.get_distribution(Id=dist_id)["Distribution"]["Status"]
        if cfg["Enabled"]:
            cfg["Enabled"] = False
            cf.update_distribution(Id=dist_id, IfMatch=etag, DistributionConfig=cfg)
            say("Distribution CloudFront : désactivation lancée (15 min environ) ; relancer make aws-pause pour la supprimer")
        elif status == "Deployed":
            cf.delete_distribution(Id=dist_id, IfMatch=etag)
            save_state(FRONT_DISTRIBUTION_ID="", FRONT_URL="")
            say("Distribution CloudFront supprimée (le bucket et les runtimes restent)")
        else:
            say("Distribution CloudFront : désactivation en cours ; relancer make aws-pause dans quelques minutes")
    say("Restent en place : runtimes AgentCore, passerelle, mémoire, Code Interpreter, bucket de la Console")


# --- Entrée ------------------------------------------------------------------------------------------
COMMANDS = {
    "gateway-create": gateway_create, "gateway-target-mcp": gateway_target_mcp, "carrier-mock": carrier_mock,
    "gateway-target-carrier": gateway_target_carrier, "gateway-tools": gateway_tools,
    "memory-create": memory_create, "memory-records": memory_records,
    "code-interpreter-create": code_interpreter_create, "api-create": api_create, "api-url": api_url,
    "front-create": front_create, "front-url": front_url, "pause": pause,
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=sorted(COMMANDS))
    ap.add_argument("rest", nargs="*")
    args = ap.parse_args()
    try:
        COMMANDS[args.command](args)
    except SystemExit:
        raise
    except Exception as exc:  # message court et nettoyé, sans pile d'appels
        say(f"Erreur : {type(exc).__name__} : {exc}"[:400])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
