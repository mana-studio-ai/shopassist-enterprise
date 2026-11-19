# Projet AgentCore CLI (module 4)

Le projet du CLI AgentCore (`npm install -g @aws/agentcore`, version figée dans `versions.md`) est à la **racine du
dépôt**, dans `agentcore/` : le CLI exige que le contexte de build Docker soit dans le dossier du projet, et nos
Dockerfiles se construisent depuis la racine (`COPY core/domain …`). Le CLI cherche `agentcore/agentcore.json` dans le
dossier courant puis dans ses parents : les commandes ci-dessous marchent depuis ce dossier comme depuis la racine.

```bash
aws sso login --profile formation
export AWS_PROFILE=formation
(cd agentcore/cdk && npm install)                    # une seule fois : dépendances de l'app CDK générée
agentcore build --region eu-central-1                # valide agentcore.json et synthétise la pile, sans rien déployer
agentcore deploy --region eu-central-1               # pile AgentCore-shopassist-default : images (CodeBuild), runtimes
agentcore status --region eu-central-1
make aws-link-runtimes                               # vérifie les liaisons entre runtimes (aucun redéploiement)
agentcore logs --runtime orchestrator
```

`agentcore/agentcore.json` déclare six runtimes, chacun construit depuis son Dockerfile du dépôt (contexte : la racine,
filtrée par `.dockerignore`) :

| Runtime | Protocole (port) | Dockerfile | Modèle |
|---|---|---|---|
| `orchestrator` | HTTP (8080 : `/invocations`, `/ping`) | `core/orchestrator/Dockerfile` | Nova Micro (routage) |
| `orders` | A2A (9000) | `agents/orders-strands/Dockerfile` | Nova 2 Lite |
| `knowledge` | A2A (9000) | `agents/knowledge-adk/Dockerfile` | Nova 2 Lite |
| `refund` | A2A (9000) | `agents/refund-maf/Dockerfile` | Nova 2 Lite |
| `analyst` | A2A (9000) | `agents/analyst/Dockerfile` | — |
| `mcp_orders` | MCP (8000 : `/mcp`) | `mcp-servers/orders/Dockerfile` | — |

Nova uniquement : `LLM_PROVIDER=bedrock`, `BEDROCK_MODEL_MAIN=eu.amazon.nova-2-lite-v1:0`,
`BEDROCK_MODEL_SMALL=eu.amazon.nova-micro-v1:0`. Les ressources créées dans la console au module 4 sont passées en
variables : garde-fou (`GUARDRAIL_ID`, `GUARDRAIL_VERSION`) et Knowledge Base (`KNOWLEDGE_BACKEND=bedrock-kb`,
`KNOWLEDGE_BASE_ID`). Pour changer une variable : `python3 scripts/cloud/agentcore_env.py set NOM VALEUR --runtime knowledge`,
puis `agentcore deploy` (la CLI 1.0.3 n'a plus d'option `deploy --env`). `make aws-set-memory` et
`make aws-set-code-interpreter` le font pour la mémoire et le Code Interpreter.

## Contrôle de santé

AgentCore vérifie chaque runtime par `GET /ping` (réponse `{"status": "Healthy"}`), **y compris en A2A**. Les quatre
agents et le serveur MCP l'exposent (`shopassist_domain.agentcore.PingMiddleware`). Sans lui, la création échoue avec
« The runtime failed its health check ».

## Liaisons entre runtimes (un seul déploiement)

Les runtimes se désignent par leur nom dans le projet, jamais par un ARN (qui contient le numéro du compte) :
`TOOLS_GATEWAY_URL=agentcore://mcp_orders` pour `orders` et `refund`, `agentcore://orders`… dans
`config/agents.aws.yaml` pour l'orchestrateur. Chaque nom est résolu au premier appel (`ListAgentRuntimes`) en
`shopassist_<cible>_<runtime>`, puis l'appel est signé en **SigV4** avec le rôle d'exécution
(`bedrock-agentcore:InvokeAgentRuntime`, politique `agentcore/policies/invoke-runtimes.json`). Pas de second passage :
`make aws-link-runtimes` vérifie seulement, après le déploiement, que chaque liaison répond.

L'identité du client voyage dans `X-Amzn-Bedrock-AgentCore-Runtime-Custom-Customer-Id` (liste blanche
`requestHeaderAllowlist` des runtimes) ; le serveur MCP refuse toujours un client qui n'est pas le client authentifié.

## Garde-fou et Knowledge Base

- `GUARDRAIL_ID` / `GUARDRAIL_VERSION` : `guardrailConfig` sur chaque appel Converse (routage de l'orchestrateur,
  Commandes, Remboursement, Connaissance) ; droit `bedrock:ApplyGuardrail`.
- `KNOWLEDGE_BACKEND=bedrock-kb` + `KNOWLEDGE_BASE_ID` : l'agent Connaissance interroge la Knowledge Base (API
  `Retrieve`, droit `bedrock:Retrieve`). En local (`KNOWLEDGE_BACKEND=local`, par défaut) : `docs/knowledge`.

## Démonstration

Sortie filmable (réponse et une ligne de trace, sans ARN, session ni indicateur de progression) :

```bash
make aws-ask Q="Où en est ma commande CMD-100002 ?"                       # orchestrateur (CUSTOMER=C001 par défaut)
make aws-ask AGENT=orders Q="Statut de la commande CMD-100002"           # un agent seul, en A2A
# → … réponse …
#   route nova-micro → a2a orders ok → tool get_tracking
```

En cas d'échec, une ligne `cause :` reprend le champ `error` de la trace. Commandes brutes du CLI :

```bash
# Agent Commandes seul (A2A 0.3) : l'identité du client passe par l'en-tête de la liste blanche
agentcore invoke --region eu-central-1 --runtime orders \
  --header "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Customer-Id: C001" \
  --payload '{"jsonrpc":"2.0","id":"demo-1","method":"message/send","params":{"message":{"kind":"message","role":"user","messageId":"demo-1","parts":[{"kind":"text","text":"Statut de la commande CMD-100002 pour le client C001"}]}}}'
# Tout le parcours : orchestrateur → agent → serveur MCP
agentcore invoke --region eu-central-1 --runtime orchestrator \
  --payload '{"customer_id":"C001","question":"Où en est ma commande CMD-100002 ?"}'
```

Le reste (passerelle, mémoire, Code Interpreter) est créé dans la console au module 4, puis par Terraform au module 5.
`make aws-destroy-manual` supprime la pile du CLI et ces ressources.

Fichiers locaux non versionnés : `agentcore/aws-targets.json` (cible de déploiement, avec le numéro du compte, créée au
premier `deploy`), `agentcore/.cli/` (état du déploiement), `agentcore/.env.local`, `agentcore/cdk/cdk.out/`.
