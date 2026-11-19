# Versions figées

Relevées le 16/11/2026 (CLI AgentCore et connecteurs Bedrock le 18/11/2026). Toute montée de version passe par une pull request et la suite d'évaluation.

| Composant | Bibliothèque | Version |
|---|---|---|
| Serveur MCP | `mcp` (SDK Python, `MCPServer`) | 2.3.0 |
| Orchestrateur | `langgraph` / `langchain-core` | 1.2.22 / 1.8.1 |
| Agent Commandes | `strands-agents` | 1.65.0 |
| Agent Remboursement | `agent-framework-core` / `agent-framework-a2a` | 1.26.0 / 1.0.0b261112 (préversion, `httpx<1` imposé) |
| Agent Connaissance | `google-adk` / `google-genai` | 2.14.1 / 2.34.0 |
| A2A (orchestrateur) | `a2a-sdk` | 1.3.0 |
| API | `fastapi` | 0.163.1 |
| CLI AgentCore | `@aws/agentcore` (npm) / `@aws/agentcore-cdk` | 1.0.3 / 1.0.3 (projet `agentcore/`, schéma version 2) |
| Agent Remboursement, Bedrock | `agent-framework-bedrock` | 1.0.0b261112 |
| Agent Connaissance, Bedrock | `litellm` | ≥ 1.80 (1.110.0 au 18/11/2026) |
| Terraform | `terraform` | ≥ 1.11 (verrou natif S3), 1.17.2 en CI |

> Note : MCP 2.x a renommé `FastMCP` en `MCPServer` (`from mcp.server.mcpserver import MCPServer`).

> Note : champs de `agentcore/agentcore.json` avec la CLI 1.0.3 (schéma `version: 2`, `managedBy: CDK`). Par runtime :
> `name` (lettres, chiffres et `_` : `mcp_orders`, pas `mcp-orders`), `build: "Container"`, `codeLocation`, `buildContextPath`,
> `dockerfile` (relatif au contexte), `entrypoint` (`.py`), `protocol` (`HTTP`, `A2A`, `MCP`, `AGUI`), `modelProvider`, `modelId`,
> `envVars` (liste de `{name, value}`). Anciens noms : `runtimes[].build.dockerfile` → `dockerfile` + `buildContextPath`,
> `environment` → `envVars`, `${runtime:...}` → plus de référence entre runtimes avant déploiement (`connections` attend un ARN).
> Le contexte de build doit être dans le projet : d'où le dossier `agentcore/` à la racine. Ports imposés : HTTP 8080, A2A 9000, MCP 8000.

## À revérifier au tournage

Ces éléments évoluent vite. Les commentaires `# à vérifier` dans le code signalent les mêmes points.

| Élément | Où | Pourquoi |
|---|---|---|
| Ressource `aws_ecs_express_gateway_service` | `infra/modules/aws/api_ecs_express` | Service récent, arguments susceptibles d'évoluer dans le provider |
| Arguments des ressources `aws_bedrockagentcore_*` | `infra/modules/aws/agentcore` | Provider AWS 6.x, ressources AgentCore ajoutées récemment |
| Format de `agentcore/agentcore.json` | `agentcore/` (racine du dépôt) | Suivre la version de la CLI : `agentcore build` valide le fichier et synthétise la pile (la 1.0.3 n'a pas de `agentcore validate`) |
| Manifeste azd des hosted agents | `infra/azure-agents` | Extension `azure.ai.agents` en préversion |
| Versions d'API Foundry (`api-version`) | `infra/modules/azure/foundry`, `scripts/azure`, `scripts/ops.py` | Préversions datées |
| `package_spec` de `google_vertex_ai_reasoning_engine` | `infra/modules/gcp/platform` | Nom historique conservé par le provider après le renommage en Agent Runtime |
| Commandes `gcloud beta agent-platform` | `cloud.mk`, `scripts/cloud` | Groupe de commandes en bêta |
| Plugins promptfoo | `security/promptfooconfig.yaml` | Noms des plugins et stratégies selon la version |

La CI (`.github/workflows/infra.yml`) exécute `terraform validate` sur chaque environnement : c'est le premier signal en cas d'écart.
