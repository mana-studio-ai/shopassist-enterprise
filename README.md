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
docker compose ps             # tous les services en « healthy »
open http://localhost:3000    # ShopAssist Console
```

Ports par défaut : MCP 8100, agents 9001 à 9004 (Commandes, Connaissance, Remboursement, Analyste), API 8080, Console 3000, Jaeger 16686. Un port déjà pris se change dans `.env` (`ORDERS_PORT=9011`, `MCP_PORT=8110`…). Avec `LLM_PROVIDER=bedrock`, les conteneurs utilisent la session SSO du poste (`aws sso login --profile formation`, dossier `~/.aws` monté en lecture-écriture pour le rafraîchissement du jeton SSO).

## Commandes utiles

```bash
make help               # toutes les commandes, avec leur description
make install && make test   # environnements Python et tests (sans cloud, modèles factices)
make dev                # pile locale sans Docker (ports 8100, 9001 à 9004), puis make api-dev (8080)
                        # port déjà pris ? DEV_PORT_BASE=9010 make dev : MCP 9110, agents 9011 à 9014
make dev-naive          # version naïve du module 1 (Nova 2 Lite, ports 9120, 9021 à 9024), puis make api-dev-naive (8081)
make scenarios          # les 6 scénarios de recette
make eval               # suite d'évaluation et portes de qualité
make redteam-local      # campagne prompt-injection-v3 (40 attaques)
```

Les commandes cloud (`aws-*`, `azure-*`, `gcp-*`, `mc-*`, exploitation, FinOps) sont dans `cloud.mk`.

## Terraform (module 3)

```bash
make bootstrap-state CLOUD=aws     # backend de state : bucket S3, puis CLOUD=azure et CLOUD=gcp
make infra-check                   # fmt, validate, tflint et checkov sur tout infra/ (Checkov en rapport)
make infra-check ENV=sandbox       # un seul environnement : un contrôle Checkov en échec fait échouer la cible
```

Sur un abonnement Azure neuf, `make bootstrap-state CLOUD=azure` enregistre d'abord le fournisseur `Microsoft.Storage` (`az provider register --namespace Microsoft.Storage --wait`), sans quoi la création du compte de stockage échoue avec `SubscriptionNotFound`. L'opération est gratuite, et sans effet si le fournisseur est déjà enregistré.

## Organisation du dépôt

| Dossier | Contenu |
|---|---|
| `infra/modules`, `infra/envs` | Modules Terraform par cloud ; environnements `aws`, `azure`, `gcp`, `multicloud`, `cicd`, `observability` |
| `infra/aws-agents`, `azure.yaml` + `infra/azure-agents` | Projets de la CLI AgentCore et d’azd (déploiement manuel des modules 4 et 6 ; azure.yaml à la racine, l’extension refuse les chemins en « .. ») |
| `config` | Catalogues d'agents par backend, URL des API, registre de gouvernance, prix |
| `evals` | Jeux de données versionnés, seuils, juges, rapports |
| `security` | Campagnes d'attaques, configuration promptfoo, empreintes des outils MCP |
| `policies` | Politiques OPA (plans Terraform) et Cedar (passerelle AgentCore) |
| `observability`, `load` | Tableau de bord Grafana, test de charge k6 |
| `docs/adr`, `docs/runbooks`, `docs/knowledge` | Décisions d'architecture, procédures d'incident, base de connaissances |
| `challenge` | Défi final : l'agent Fidélité |
| `.github/workflows` | Pipelines `app`, `infra`, `whoami` |

## Suivre la formation

Chaque module a son tag, qui fige la version du dépôt utilisée au tournage : `git checkout module-04`. Le dépôt est complet dès le module 0 (le code est fourni) ; seuls tes fichiers `.env`, `terraform.tfvars` et `infra/backend-*.hcl` évoluent au fil des modules.

## Règles de contenu

Les données sont fictives (clients Sarah Martin, Karim Benali, Léa Dubois, Thomas Leroy). Aucun secret n'est stocké dans le repo : identités managées et jetons temporaires uniquement.
