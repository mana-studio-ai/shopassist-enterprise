# ShopAssist Enterprise

Plateforme multi-agents de support client et d'opérations pour une marketplace e-commerce, déployée sur **AWS**, **Azure** et **Google Cloud**, à la main puis avec **Terraform**.

Repo fourni de la formation « Agents IA en production : AWS, Azure, GCP et Terraform ». Tout le code et toute l'infrastructure sont prêts à l'emploi : on les configure, on les déploie, on les exploite.

## Architecture

| Composant | Dossier | Techno | Protocole |
|---|---|---|---|
| Domaine et règles métier | `core/domain` | Python | — |
| Orchestrateur | `core/orchestrator` | LangGraph | HTTP |
| Agent Commandes | `agents/orders-strands` | Strands Agents | A2A |
| Agent Connaissance | `agents/knowledge-adk` | Google ADK | A2A |
| Agent Remboursement | `agents/refund-maf` | Microsoft Agent Framework | A2A |
| Agent Analyste | `agents/analyst` | LangGraph + bac à sable | A2A |
| Serveur d'outils | `mcp-servers/orders` | SDK MCP Python 2.x | MCP (streamable HTTP) |
| API | `api` | FastAPI | HTTP + streaming |
| Front | `console` | React + Vite | — |
| Infrastructure | `infra` | Terraform | — |

**Un environnement Python par composant.** Les SDK natifs des trois clouds imposent des versions différentes des bibliothèques A2A et MCP. Chaque composant a donc son propre `pyproject.toml`, son propre environnement virtuel et son propre conteneur, comme en production où chacun tourne dans son runtime.

## Démarrage rapide

```bash
cp .env.example .env          # choisir LLM_PROVIDER : bedrock, foundry ou gemini
docker compose up -d --build
open http://localhost:3000    # ShopAssist Console
```

## Suivre la formation

Chaque module a son tag : `git checkout module-04` donne l'état du projet au début du module 4.

## Règles de contenu

Les données sont fictives (clients Sarah Martin, Karim Benali, Léa Dubois, Thomas Leroy). Aucun secret n'est stocké dans le repo : identités managées et jetons temporaires uniquement.
