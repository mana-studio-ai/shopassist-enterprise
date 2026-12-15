"""Appels entre runtimes AgentCore (module 4) : adresses, signature SigV4, identité du client, contrôle de santé.

Sur AgentCore Runtime, chaque runtime est appelé par l'API `InvokeAgentRuntime`, exposée en HTTPS :
    https://bedrock-agentcore.<région>.amazonaws.com/runtimes/<ARN encodé>/invocations
et chaque appel est signé en SigV4 avec le rôle d'exécution de l'appelant (droit bedrock-agentcore:InvokeAgentRuntime).

Pour ne jamais écrire d'ARN (donc de numéro de compte) dans le dépôt, un runtime est désigné par son nom dans le
projet : `agentcore://orders`. Il est résolu au premier appel (`ListAgentRuntimes`) en `shopassist_<cible>_orders`,
le nom que donne le CLI AgentCore (cible : AGENTCORE_TARGET, `default` par défaut).

Ce module ne dépend que de botocore (importé au premier appel) : il sert à l'orchestrateur (httpx) comme aux agents
(httpx2, client MCP).
"""
from __future__ import annotations

import base64
import contextvars
import hashlib
import json
import os
import re
import time
import uuid
from functools import lru_cache
from urllib.parse import quote, urlsplit

SERVICE = "bedrock-agentcore"
SCHEME = "agentcore://"
GATEWAY_SCHEME = "agentcore-gateway://"     # passerelle d'outils désignée par son nom (module 4.6)
CUSTOMER_HEADER = "x-customer-id"
# AgentCore ne transmet au conteneur que les en-têtes de sa liste blanche (requestHeaderAllowlist) ; ce préfixe y est
# toujours accepté. Les deux en-têtes sont envoyés, les serveurs lisent l'un ou l'autre.
AGENTCORE_CUSTOMER_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Customer-Id"
# Foundry (hosted agents, module 6.4) : la passerelle ne transmet que les en-têtes préfixés x-client-*.
FOUNDRY_CUSTOMER_HEADER = "x-client-customer-id"
SESSION_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"
# Jeton JWT du client final (module 5.1), propagé de l'orchestrateur à l'agent Commandes, qui le présente à la
# passerelle : Policy (module 5.2) décide alors avec l'identité du client, pas avec celle du service.
USER_TOKEN_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-User-Token"
user_token: contextvars.ContextVar[str | None] = contextvars.ContextVar("user_token", default=None)
_HOST = re.compile(r"^bedrock-agentcore\.([a-z0-9-]+)\.amazonaws\.com$")
_ARN = re.compile(r"^arn:aws[a-z-]*:bedrock-agentcore:([a-z0-9-]+):\d{12}:runtime/[A-Za-z0-9_-]+$")


def region() -> str:
    return os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "eu-central-1"


def is_agentcore_url(url: str) -> bool:
    return url.startswith(SCHEME) or bool(_HOST.match(urlsplit(url).hostname or ""))


def is_gateway_url(url: str) -> bool:
    return url.startswith(GATEWAY_SCHEME) or (urlsplit(url).hostname or "").find(".gateway.bedrock-agentcore.") > 0


@lru_cache(maxsize=8)
def resolve_gateway(url: str) -> str:
    """`agentcore-gateway://<nom>` → URL MCP de la passerelle (ListGateways) ; une URL HTTPS est renvoyée telle quelle."""
    if not url.startswith(GATEWAY_SCHEME):
        return url
    import boto3
    name = url[len(GATEWAY_SCHEME):].strip("/")
    ctl = boto3.client("bedrock-agentcore-control", region_name=region())
    for gw in ctl.list_gateways().get("items", []):
        if gw.get("name") == name:
            return ctl.get_gateway(gatewayIdentifier=gw["gatewayId"])["gatewayUrl"]
    raise LookupError(f"Passerelle {name} introuvable : est-elle créée (make aws-gateway-create) ?")


_TOKEN: dict[str, tuple[str, float]] = {}


def gateway_token(secret_name: str | None = None) -> str:
    """Jeton Cognito (client « agents », flux client_credentials) pour entrer dans la passerelle, mis en cache.

    Le secret du client est lu dans Secrets Manager (GATEWAY_CLIENT_SECRET_NAME) : il n'est jamais dans le code.
    """
    import httpx
    secret_name = secret_name or os.getenv("GATEWAY_CLIENT_SECRET_NAME", "shopassist/gateway-agents-client")
    cached = _TOKEN.get(secret_name)
    if cached and cached[1] > time.time() + 60:
        return cached[0]
    import boto3
    cfg = json.loads(boto3.client("secretsmanager", region_name=region()).get_secret_value(SecretId=secret_name)["SecretString"])
    r = httpx.post(cfg["token_url"], data={"grant_type": "client_credentials", "scope": cfg["scope"]},
                   auth=(cfg["client_id"], cfg["client_secret"]), timeout=30)
    r.raise_for_status()
    token = r.json()
    _TOKEN[secret_name] = (token["access_token"], time.time() + int(token.get("expires_in", 3600)))
    return token["access_token"]


def runtime_name(name: str, target: str | None = None) -> str:
    """Nom AgentCore d'un runtime du projet : shopassist_<cible>_<runtime> (nommage du CLI AgentCore 1.0.3)."""
    project = os.getenv("AGENTCORE_PROJECT", "shopassist")
    return f"{project}_{target or os.getenv('AGENTCORE_TARGET', 'default')}_{name}"


def runtime_url(arn: str, mcp: bool = False) -> str:
    """URL HTTPS d'un runtime. A2A : la base des appels (Agent Card sous /.well-known/). MCP : le point /mcp."""
    m = _ARN.match(arn)
    if not m:
        raise ValueError(f"ARN de runtime AgentCore invalide : {arn}")
    base = f"https://bedrock-agentcore.{m.group(1)}.amazonaws.com/runtimes/{quote(arn, safe='')}/invocations"
    return base + "?qualifier=DEFAULT" if mcp else base + "/"


@lru_cache(maxsize=32)
def _resolve_arn(name: str, target: str | None = None) -> str:
    import boto3
    client = boto3.client("bedrock-agentcore-control", region_name=region())
    wanted, token = runtime_name(name, target), None
    while True:
        page = client.list_agent_runtimes(**({"nextToken": token} if token else {}))
        for rt in page.get("agentRuntimes", []):
            if rt.get("agentRuntimeName") == wanted:
                return rt["agentRuntimeArn"]
        token = page.get("nextToken")
        if not token:
            raise LookupError(f"Runtime AgentCore {wanted} introuvable : est-il déployé ?")


def resolve(url: str, mcp: bool = False, target: str | None = None) -> str:
    """`agentcore://<runtime>` → URL HTTPS du runtime déployé ; toute autre URL est renvoyée telle quelle.

    `target` : une autre cible que AGENTCORE_TARGET (canary du module 15.5 : runtimes de la nouvelle version)."""
    if not url.startswith(SCHEME):
        return url
    return runtime_url(_resolve_arn(url[len(SCHEME):].strip("/"), target), mcp=mcp)


def session_id(key: str | None = None) -> str:
    """Identifiant de session AgentCore (33 caractères au moins).

    Sans clé : un nouvel identifiant (une session, donc une microVM, par appel). Avec une clé (le thread_id d'une
    conversation) : toujours le même identifiant, pour que la reprise après approbation arrive dans la microVM qui
    garde l'état du graphe, tant que la session n'a pas expiré.
    """
    if key:
        return f"shopassist-{hashlib.sha256(key.encode()).hexdigest()[:40]}"
    return f"shopassist-{uuid.uuid4().hex}{uuid.uuid4().hex[:8]}"


def identity_headers(customer_id: str | None) -> dict[str, str]:
    if not customer_id:
        return {}
    return {CUSTOMER_HEADER: customer_id, AGENTCORE_CUSTOMER_HEADER: customer_id, FOUNDRY_CUSTOMER_HEADER: customer_id}


def customer_from_headers(headers: dict[bytes, bytes]) -> str | None:
    """Client authentifié transmis par l'appelant (en-tête direct en local, préfixé AgentCore ou Foundry en cloud)."""
    value = (headers.get(CUSTOMER_HEADER.encode()) or headers.get(AGENTCORE_CUSTOMER_HEADER.lower().encode())
             or headers.get(FOUNDRY_CUSTOMER_HEADER.encode()))
    return value.decode() if value else None


def bearer_of(value: str | None) -> str | None:
    """Jeton d'un en-tête « Authorization: Bearer … » (None sinon)."""
    if value and value[:7].lower() == "bearer ":
        return value[7:].strip() or None
    return None


def jwt_claims(token: str | None) -> dict:
    """Claims d'un JWT, sans vérifier la signature : à n'utiliser que derrière un vérificateur (runtime AgentCore en
    mode CUSTOM_JWT, passerelle), qui a déjà validé le jeton. Jeton illisible : {}."""
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except Exception:
        return {}


def user_token_from_headers(headers: dict[bytes, bytes]) -> str | None:
    """Jeton du client final : en-tête propagé par l'orchestrateur, ou Authorization reçu par un runtime JWT."""
    value = headers.get(USER_TOKEN_HEADER.lower().encode())
    if value:
        return value.decode()
    auth = headers.get(b"authorization")
    return bearer_of(auth.decode()) if auth else None


def sigv4_headers(method: str, url: str, headers: dict[str, str], body: bytes | None, credentials=None) -> dict[str, str]:
    """En-têtes de signature SigV4 (Authorization, X-Amz-Date, X-Amz-Security-Token) d'une requête vers AgentCore."""
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    if credentials is None:
        import botocore.session
        credentials = botocore.session.get_session().get_credentials()
        if credentials is None:
            raise RuntimeError("Aucun identifiant AWS pour signer l'appel AgentCore (rôle ou session SSO)")
    host = urlsplit(url).hostname or ""
    m = _HOST.match(host)
    signed = {k: v for k, v in headers.items() if k.lower() in ("content-type", SESSION_HEADER.lower())
              or k.lower().startswith("x-amzn-bedrock-agentcore-runtime-custom-") or k.lower() == CUSTOMER_HEADER}
    request = AWSRequest(method=method, url=url, data=body or b"", headers=signed)
    SigV4Auth(credentials, SERVICE, m.group(1) if m else region()).add_auth(request)
    return {k: v for k, v in request.headers.items() if k.lower() in ("authorization", "x-amz-date", "x-amz-security-token")}


def sigv4_auth(auth_base):
    """Classe d'authentification SigV4 pour httpx ou httpx2 (même interface `Auth`) : `sigv4_auth(httpx.Auth)()`."""

    class SigV4(auth_base):
        requires_request_body = True

        def __init__(self, credentials=None):
            self.credentials = credentials

        def auth_flow(self, request):
            request.headers.update(sigv4_headers(request.method, str(request.url), dict(request.headers),
                                                 request.content, self.credentials))
            yield request

    return SigV4


def guardrail_config() -> dict | None:
    """Garde-fou Bedrock (module 4.6) pour les appels Converse, si GUARDRAIL_ID est défini."""
    if not os.getenv("GUARDRAIL_ID"):
        return None
    return {"guardrailIdentifier": os.environ["GUARDRAIL_ID"], "guardrailVersion": os.getenv("GUARDRAIL_VERSION", "DRAFT")}


# Hosted agents Foundry (A2A) : la passerelle appelle POST /a2a ou POST /invocations/a2a, et lit la carte sous
# /invocations/a2a/.well-known/agent-card.json. Nos serveurs A2A servent tout à la racine : on réécrit le chemin.
FOUNDRY_A2A_PREFIXES = ("/invocations/a2a", "/a2a")


def foundry_a2a_path(path: str) -> str:
    for prefix in FOUNDRY_A2A_PREFIXES:
        if path == prefix or path.startswith(prefix + "/"):
            return path[len(prefix):] or "/"
    return path


class PingMiddleware:
    """GET /ping (AgentCore Runtime) et GET /readiness (hosted agents Foundry) : contrôle de santé, tous protocoles.

    Réécrit aussi les chemins A2A des hosted agents Foundry (/a2a, /invocations/a2a/…) vers la racine du serveur A2A,
    et y recopie le client des métadonnées du message dans l'en-tête x-client-customer-id (non relayé par la passerelle).
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path") == "/responses" and scope.get("method") == "POST":
            return await self._responses(scope, receive, send)
        if scope["type"] == "http" and (path := foundry_a2a_path(scope.get("path", ""))) != scope.get("path"):
            scope = {**scope, "path": path, "raw_path": path.encode()}
            if scope.get("method") == "POST":       # client du message A2A -> en-tête lu par les agents
                from .a2a_compat import _replay, customer_from_metadata, read_body
                body = await read_body(receive)
                receive = _replay(body)
                names = {k.lower() for k, _ in scope.get("headers", [])}
                if (customer := customer_from_metadata(body)) and FOUNDRY_CUSTOMER_HEADER.encode() not in names:
                    scope["headers"] = [*scope.get("headers", []), (FOUNDRY_CUSTOMER_HEADER.encode(), customer.encode())]
        elif scope["type"] == "http" and scope.get("method") == "POST" and os.getenv("CLOUD") == "gcp":
            # Agent Runtime (module 8.5) : en-têtes x-* non relayés -> client lu dans les métadonnées du message
            names = {k.lower() for k, _ in scope.get("headers", [])}
            if not names & {CUSTOMER_HEADER.encode(), AGENTCORE_CUSTOMER_HEADER.lower().encode(), FOUNDRY_CUSTOMER_HEADER.encode()}:
                from .a2a_compat import _replay, customer_from_metadata, read_body
                body = await read_body(receive)
                receive = _replay(body)
                if customer := customer_from_metadata(body):
                    scope = {**scope, "headers": [*scope.get("headers", []), (FOUNDRY_CUSTOMER_HEADER.encode(), customer.encode())]}
        if scope["type"] == "http" and scope.get("path") in ("/ping", "/readiness") and scope.get("method") in ("GET", "HEAD"):
            body = json.dumps({"status": "Healthy", "time_of_last_update": int(time.time())}).encode()
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        return await self.app(scope, receive, send)


    async def _responses(self, scope, receive, send):
        """Protocole « responses » (playground Foundry) : la question devient un SendMessage A2A 1.0 interne."""
        import uuid

        from . import responses_api
        from .a2a_compat import _replay, read_body
        try:
            body = json.loads(await read_body(receive) or b"{}")
        except ValueError:
            body = {}
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        question, customer = responses_api.input_text(body), responses_api.customer(headers)
        if not question:
            status, ctype, out = responses_api.error("Requête Responses sans texte utilisateur.")
        else:
            message = {"messageId": str(uuid.uuid4()), "role": "ROLE_USER", "parts": [{"text": question}]}
            if customer:
                message["metadata"] = {"customer_id": customer}
            rpc = json.dumps({"jsonrpc": "2.0", "id": "responses", "method": "SendMessage",
                              "params": {"message": message}}).encode()
            inner = [(b"content-type", b"application/json"), (b"a2a-version", b"1.0"),
                     (b"content-length", str(len(rpc)).encode())]
            if customer:
                inner.append((FOUNDRY_CUSTOMER_HEADER.encode(), customer.encode()))
            chunks: list[bytes] = []

            async def capture(message):
                if message["type"] == "http.response.body":
                    chunks.append(message.get("body", b""))

            await self.app({**scope, "path": "/", "raw_path": b"/", "headers": inner}, _replay(rpc), capture)
            try:
                result = json.loads(b"".join(chunks)).get("result") or {}
                status, ctype, out = responses_api.reply(responses_api.a2a_text(result) or "(pas de réponse)", body)
            except (ValueError, AttributeError):
                status, ctype, out = responses_api.error("Réponse A2A illisible.", 502)
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", ctype.encode()), (b"content-length", str(len(out)).encode())]})
        await send({"type": "http.response.body", "body": out})


class A2AVersionMiddleware:
    """En-tête A2A-Version par défaut pour un serveur A2A 1.x.

    a2a-sdk interprète une requête sans en-tête A2A-Version comme du protocole 0.3. Or AgentCore Runtime ne transmet
    au conteneur que les en-têtes de sa liste blanche : l'en-tête envoyé par le client (1.0) n'arrive pas, et le
    serveur répond « A2A version '0.3' is not supported ». Sans en-tête, on considère donc la version du serveur.
    """

    def __init__(self, app, version: str = "1.0"):
        self.app, self.version = app, version.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and not any(k.lower() == b"a2a-version" for k, _ in scope.get("headers") or []):
            scope = {**scope, "headers": [*scope.get("headers", []), (b"a2a-version", self.version)]}
        return await self.app(scope, receive, send)
