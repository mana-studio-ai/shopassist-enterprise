# Versions figées

Relevées le 16/11/2026. Toute montée de version passe par une pull request et la suite d'évaluation.

| Composant | Bibliothèque | Version |
|---|---|---|
| Serveur MCP | `mcp` (SDK Python, `MCPServer`) | 2.3.0 |
| Orchestrateur | `langgraph` / `langchain-core` | 1.2.22 / 1.8.1 |
| Agent Commandes | `strands-agents` | 1.65.0 |
| Agent Remboursement | `agent-framework-core` / `agent-framework-a2a` | 1.26.0 / 1.0.0b261112 (préversion, `httpx<1` imposé) |
| Agent Connaissance | `google-adk` / `google-genai` | 2.14.1 / 2.34.0 |
| A2A (orchestrateur) | `a2a-sdk` | 1.3.0 |
| API | `fastapi` | 0.163.1 |
| CLI AgentCore | `@aws/agentcore` (npm) | 1.x (à figer au tournage) |
| Terraform | `terraform` | ≥ 1.11 (verrou natif S3), 1.17.2 en CI |

> Note : MCP 2.x a renommé `FastMCP` en `MCPServer` (`from mcp.server.mcpserver import MCPServer`).

## À revérifier au tournage

Ces éléments évoluent vite. Les commentaires `# à vérifier` dans le code signalent les mêmes points.

| Élément | Où | Pourquoi |
|---|---|---|
| Ressource `aws_ecs_express_gateway_service` | `infra/modules/aws/api_ecs_express` | Service récent, arguments susceptibles d'évoluer dans le provider |
| Arguments des ressources `aws_bedrockagentcore_*` | `infra/modules/aws/agentcore` | Provider AWS 6.x, ressources AgentCore ajoutées récemment |
| Format de `agentcore.json` | `infra/aws-agents` | Suivre la version de la CLI `@aws/agentcore` (`agentcore validate`) |
| Manifeste azd des hosted agents | `infra/azure-agents` | Extension `azure.ai.agents` en préversion |
| Versions d'API Foundry (`api-version`) | `infra/modules/azure/foundry`, `scripts/azure`, `scripts/ops.py` | Préversions datées |
| `package_spec` de `google_vertex_ai_reasoning_engine` | `infra/modules/gcp/platform` | Nom historique conservé par le provider après le renommage en Agent Runtime |
| Commandes `gcloud beta agent-platform` | `cloud.mk`, `scripts/cloud` | Groupe de commandes en bêta |
| Plugins promptfoo | `security/promptfooconfig.yaml` | Noms des plugins et stratégies selon la version |

La CI (`.github/workflows/infra.yml`) exécute `terraform validate` sur chaque environnement : c'est le premier signal en cas d'écart.
