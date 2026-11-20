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

## Modèles Azure (relevés le 20/11/2026, ressource Foundry en `swedencentral`)

| Rôle | Déploiement | Modèle (version) | Type | Retrait annoncé |
|---|---|---|---|---|
| Principal | `chat-main-eu` | `gpt-5.5` (2026-04-24) | Data Zone Standard UE, 100 k jetons/min | 26/10/2027 |
| Petit | `chat-small-eu` | `gpt-5.4-mini` (2026-03-17) | Data Zone Standard UE, 100 k jetons/min | 21/09/2027 |
| Embedding (mémoire, 6.6) | `embed-eu` | `text-embedding-3-small` (1) | Data Zone Standard UE, 100 k jetons/min | — |

> Choix : la famille GPT-6 (Astra, Sol, Luna, Terra) est déployable en Data Zone Standard UE, mais elle n'apparaît pas encore dans
> le tableau « outils par modèle » de Foundry Agent Service (limits-quotas-regions, 18/11/2026) : A2A, Foundry IQ, MCP et
> OpenAPI n'y sont documentés que jusqu'à `gpt-5.5`. `gpt-5.5` et `gpt-5.4-mini` y sont marqués « Yes » pour ces quatre outils
> (`gpt-5-mini` ne l'est pas pour A2A). Mise à niveau automatique : `OnceCurrentVersionExpired`.

## Azure, choix de production (relevés du 20 et du 21/11/2026, `swedencentral`)

| Élément | Choix | Pourquoi |
|---|---|---|
| Console (6.8) | Site statique d'un compte de stockage (`$web`, HTTPS, Standard LRS) | Static Web Apps n'existe dans l'UE qu'en West Europe, et cette région refuse les nouveaux clients (`RequestDisallowedByAzure`, 20/11/2026) |
| Passerelle IA (7.2) | API Management **Basic v2**, ≈ 0,24 €/h, créé et supprimé autour du tournage | Consumption n'a pas `llm-token-limit` ; Developer coûte 0,06 €/h mais demande 30 à 45 min de création. `az apim create` (CLI 2.93) ne connaît pas les niveaux v2 : création par l'API ARM `2024-05-01` |
| Private Endpoint (7.3) | Un seul, sur le Key Vault : ≈ 0,009 €/h, plus 0,45 €/mois par zone DNS privée | Démonstration minimale ; Foundry, Search et la Console restent publics (hosted agents, poste de tournage) |
| Traces (7.4) | Connexion `AppInsights` du projet + `langchain-azure-ai[opentelemetry]` **1.2.0** et `azure-monitor-opentelemetry` 1.8.12 dans l'orchestrateur | À partir de la 1.2.1, `langchain-azure-ai` exige `azure-ai-contentunderstanding` en préversion |
| Évaluations (7.5) | API Evaluations du projet (`/openai/v1/evals`), évaluateurs `builtin.task_completion` et `builtin.task_adherence`, juge `chat-main-eu` | Stable et filmable ; `azd ai eval` (extension `azure.ai.evaluations` 1.0.0-beta.2) est encore en bêta |
| Coûts (7.7) | Cost Management `2025-03-01`, filtre d'étiquette `Project = shopassist`, héritage des étiquettes activé | Les étiquettes ne s'appliquent pas aux coûts passés : `make azure-tags` le plus tôt possible |
| Terraform (7.6) | `infra/envs/azure` reprend les noms de la version manuelle | Les commandes `make` du module 6 restent valables après `terraform apply` |

## À revérifier au tournage

Ces éléments évoluent vite. Les commentaires `# à vérifier` dans le code signalent les mêmes points.

| Élément | Où | Pourquoi |
|---|---|---|
| Ressource `aws_ecs_express_gateway_service` | `infra/modules/aws/api_ecs_express` | Service récent, arguments susceptibles d'évoluer dans le provider |
| Arguments des ressources `aws_bedrockagentcore_*` | `infra/modules/aws/agentcore` | Provider AWS 6.x, ressources AgentCore ajoutées récemment |
| Format de `agentcore/agentcore.json` | `agentcore/` (racine du dépôt) | Suivre la version de la CLI : `agentcore build` valide le fichier et synthétise la pile (la 1.0.3 n'a pas de `agentcore validate`) |
| Manifeste azd des hosted agents | `azure.yaml` (racine) + `infra/azure-agents` | Extension `azure.ai.agents` en préversion |
| Versions d'API Foundry (`api-version`) | `infra/modules/azure/foundry`, `scripts/azure`, `scripts/ops.py` | Préversions datées |
| Politiques `llm-token-limit` / `llm-emit-token-metric` | `scripts/azure/prod7.py`, `infra/modules/azure/apim_ai_gateway` | Niveaux pris en charge selon la documentation APIM (Consumption exclu pour `llm-token-limit`) |
| Modes azd `AZD_FOUNDRY_ACR_MODE` / `AZD_FOUNDRY_MONITORING_MODE` | `scripts/azure/prod7.py`, `cloud.mk` | Extension `azure.ai.agents` : `none`, `create`, `reuse-connect`, `already-connected` |
| `package_spec` de `google_vertex_ai_reasoning_engine` | `infra/modules/gcp/platform` | Nom historique conservé par le provider après le renommage en Agent Runtime |
| Commandes `gcloud beta agent-platform` | `cloud.mk`, `scripts/cloud` | Groupe de commandes en bêta |
| Plugins promptfoo | `security/promptfooconfig.yaml` | Noms des plugins et stratégies selon la version |

La CI (`.github/workflows/infra.yml`) exécute `terraform validate` sur chaque environnement : c'est le premier signal en cas d'écart.
