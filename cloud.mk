# Commandes cloud utilisées dans les vidéos (modules 4 à 16). Inclus par le Makefile.
# Les valeurs viennent du fichier .env (copié depuis .env.example) ou des sorties Terraform.
-include .env
export $(shell [ -f .env ] && sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' .env)

AWS_REGION ?= eu-central-1
AZURE_RG ?= rg-shopassist-dev
AZURE_LOCATION ?= swedencentral
GCP_REGION ?= europe-west1
TAG ?= 1
comma := ,
# AS est aussi une variable implicite de make (assembleur, « as ») : on l'ignore quand elle vaut « as ».
OPS = $(PY) scripts/ops.py
TF = terraform -chdir=infra/envs
AWS_ACCOUNT = $$(aws sts get-caller-identity --query Account --output text)
ECR = $(AWS_ACCOUNT).dkr.ecr.$(AWS_REGION).amazonaws.com
CUSTOMER ?= C001

.PHONY: check-tools bootstrap-state infra-check backends-refresh aws-runtime-arn aws-runtime-url aws-link-runtimes aws-ask

check-tools:          ## Vérifie les outils du poste (module 0)
	@scripts/check-tools.sh

bootstrap-state:      ## Backend de state Terraform : make bootstrap-state CLOUD=aws|azure|gcp
	scripts/bootstrap-state.sh $(CLOUD)

# Sans ENV : tout infra/, Checkov en --soft-fail (rapport). Avec ENV=sandbox : un seul environnement, et un
# contrôle Checkov en échec fait échouer la cible (porte de qualité, module 3.6).
INFRA_SCOPE = $(if $(ENV),infra/envs/$(ENV),infra)
infra-check:          ## fmt, validate, tflint et checkov (comme le job de CI) ; ENV=sandbox pour un seul environnement
	terraform fmt -check -recursive $(INFRA_SCOPE)
	@for d in $(if $(ENV),infra/envs/$(ENV)/,infra/envs/*/); do echo "→ $$d"; (cd $$d && terraform init -backend=false -input=false >/dev/null && terraform validate) || exit 1; done
	tflint --recursive --chdir $(INFRA_SCOPE)
	checkov -d $(INFRA_SCOPE) --framework terraform --quiet $(if $(ENV),,--soft-fail)

backends-refresh:     ## Met à jour config/backends.yaml avec les URL d'API des trois clouds
	@printf 'local: { api_url: "" }\n' > config/backends.yaml
	@for c in aws azure gcp; do u=$$($(TF)/$$c output -raw api_url 2>/dev/null || true); printf '%s: { api_url: "%s" }\n' $$c "$$u" >> config/backends.yaml; done
	@printf 'multicloud: { api_url: "%s" }\n' "$$($(TF)/aws output -raw api_url 2>/dev/null || true)" >> config/backends.yaml
	@cat config/backends.yaml

# --- AWS (modules 4 et 5) ----------------------------------------------------------------------------
aws-push-images:      ## Pousse les images des composants dans ECR (noms shopassist-<composant>, comme envs/aws)
	aws ecr get-login-password --region $(AWS_REGION) | docker login --username AWS --password-stdin $(ECR)
	@for c in core/orchestrator:shopassist-orchestrator agents/orders-strands:shopassist-orders agents/knowledge-adk:shopassist-knowledge agents/refund-maf:shopassist-refund agents/analyst:shopassist-analyst mcp-servers/orders:shopassist-mcp-orders; do \
	  dir=$${c%%:*}; repo=$${c##*:}; \
	  aws ecr describe-repositories --repository-names $$repo >/dev/null 2>&1 || aws ecr create-repository --repository-name $$repo --image-scanning-configuration scanOnPush=true >/dev/null; \
	  docker buildx build --platform linux/arm64 -f $$dir/Dockerfile -t $(ECR)/$$repo:$(TAG) --push . ; done

# 4.9 : image x86_64 (Fargate X86_64), construite sans émulation ; sortie sans numéro de compte.
API_PLATFORM ?= linux/amd64
aws-push-api:         ## 4.9 Construit et pousse l'image de l'API dans ECR (shopassist-api:$(TAG))
	@aws ecr describe-repositories --repository-names shopassist-api >/dev/null 2>&1 || \
	  { aws ecr create-repository --repository-name shopassist-api --image-scanning-configuration scanOnPush=true >/dev/null && echo "Dépôt ECR shopassist-api créé"; }
	@aws ecr get-login-password --region $(AWS_REGION) | docker login --username AWS --password-stdin $(ECR) >/dev/null 2>&1 && echo "Connexion au registre ECR : OK"
	@echo "Construction de l'image ($(API_PLATFORM))…"
	@docker buildx build --quiet --platform $(API_PLATFORM) -f api/Dockerfile -t $(ECR)/shopassist-api:$(TAG) --push . >/dev/null
	@echo "Image shopassist-api:$(TAG) poussée dans ECR"

aws-api-create:       ## 4.9 Service ECS Express shopassist-api (port 8080, CLOUD=aws, orchestrateur désigné par son nom)
	$(MANUAL) api-create $(TAG)

aws-api-url:          ## 4.9 URL publique de l'API
	$(MANUAL) api-url

aws-api-tasks:        ## 4.9 Tâches de l'API en service et leur image (après une mise à jour : attendre une seule tâche)
	@for t in $$(aws ecs list-tasks --cluster default --service-name shopassist-api --desired-status RUNNING --query taskArns --output text); do \
	  aws ecs describe-tasks --cluster default --tasks $$t --query "tasks[0].[lastStatus,containers[0].image]" --output text \
	    | sed 's|[^ \t]*/||'; done

aws-api-health:       ## 4.9 GET /health sur l'API déployée
	@curl -s "$$($(PY) scripts/aws/manual.py api-url)/health"; echo

# --- Module 5 (méthode hybride) : scripts/aws/manual5.py -------------------------------------------------
MANUAL5 = @$(PY) scripts/aws/manual5.py

aws-users-create:     ## 5.1 Clients de test sarah (C001), karim (C002), ops (OPS) ; claim customer_id dans le jeton
	$(MANUAL5) users-create

aws-cognito-info:     ## 5.1 URL de découverte et clients de l'annuaire Cognito (sans secret)
	$(MANUAL5) cognito-info

# USER est aussi la variable du shell (nom d'utilisateur du poste) : on ne la prend que sur la ligne de commande.
TEST_USER = $(if $(filter command line,$(origin USER)),$(USER),sarah)
aws-token:            ## 5.1 Jeton d'un client de test, à capturer : TOKEN=$$(make -s aws-token USER=sarah)
	$(MANUAL5) token $(TEST_USER)

JWT ?= on
aws-orchestrator-jwt: ## 5.1 Entrée JWT (Cognito) sur le runtime orchestrator, puis agentcore deploy ; JWT=off pour revenir à IAM
	$(MANUAL5) orchestrator-jwt $(JWT)

aws-invoke-raw:       ## 5.1 Appel HTTPS direct de l'orchestrateur : make aws-invoke-raw [TOKEN=...] (jeton jamais affiché)
	@TOKEN="$(TOKEN)" $(PY) scripts/aws/manual5.py invoke-raw

aws-identity-list:    ## 5.1 Fournisseurs d'identifiants (sans valeur) et identités de workload
	$(MANUAL5) identity-list

aws-policy-create:    ## 5.2 Moteur shopassist_policies + politiques Cedar (get_order_status générée en langage naturel)
	$(MANUAL5) policy-create

MODE ?= LOG_ONLY
aws-policy-attach:    ## 5.2 Attache le moteur à la passerelle : make aws-policy-attach MODE=LOG_ONLY|ENFORCE
	$(MANUAL5) policy-attach $(MODE)

aws-policy-decisions: ## 5.2 Dernières décisions de Policy (allow, deny, would deny)
	$(MANUAL5) policy-decisions

aws-loyalty-up:       ## 18.2 Plan puis apply de l'agent Fidélité sur la pile AWS (module loyalty_agent)
	@$(TF)/aws plan -input=false -no-color -var staging=true -target=module.loyalty -out=loyalty.tfplan \
	  | grep -E "will be created|^Plan:" | sed -E 's/^  # //; s/module\.loyalty\[0\]\.//'
	@$(TF)/aws apply -input=false -no-color loyalty.tfplan | grep -E "^Apply complete"

loyalty-demo:         ## 18.2 Sarah demande un geste (15 €), puis 50 € (validation humaine) : make loyalty-demo [BACKEND=aws]
	@cd scripts && ../$(PY) loyalty_demo.py --backend $(BACKEND)

aws-loyalty-policy-test: ## 18.2 Politique Cedar de l'agent Fidélité, appelée directement sur la passerelle (jeton de Sarah)
	@challenge/loyalty-agent/.venv/bin/python scripts/aws/loyalty_check.py

aws-iam-show:         ## 5.3 Droits du rôle d'exécution d'un runtime, en résumé : make aws-iam-show AGENT=orders
	$(MANUAL5) iam-show $(AGENT)

aws-transaction-search: ## 5.4 Active Transaction Search (une fois par compte, relançable)
	$(MANUAL5) transaction-search

aws-traces-last:      ## 5.4 Dernière trace de l'orchestrateur en arbre (spans, durées, tokens) ; SESSION=demo-obs pour une session
	$(MANUAL5) traces-last $(SESSION)

SAMPLING ?= 20
aws-eval-online-create: ## 5.5 Évaluation en ligne de l'orchestrateur (20 % ; Helpfulness, Correctness, ToolSelectionAccuracy, Harmfulness)
	$(MANUAL5) eval-online-create $(SAMPLING)

aws-eval-results:     ## 5.5 Moyennes par évaluateur et pire session avec l'explication du juge
	$(MANUAL5) eval-results

aws-eval-ondemand:    ## 5.5 Évaluation à la demande d'une session : make aws-eval-ondemand SESSION=…
	$(MANUAL5) eval-ondemand $(SESSION)

# ID : celui de make aws-memory-create / aws-code-interpreter-create (.aws-manual.env), ou ID=... (ressource console)
state_id = $(or $(ID),$(shell sed -n 's/^$(1)=//p' .aws-manual.env 2>/dev/null))
aws-set-memory:       ## 4.7 Branche la mémoire sur l'orchestrateur puis redéploie : make aws-set-memory [ID=...]
	@id="$(call state_id,MEMORY_ID)"; [ -n "$$id" ] || { echo "ID absent : make aws-memory-create ou ID=..."; exit 1; }; \
	{ grep -q '^AGENTCORE_MEMORY_ID=' .env && sed -i "s|^AGENTCORE_MEMORY_ID=.*|AGENTCORE_MEMORY_ID=$$id|" .env || echo "AGENTCORE_MEMORY_ID=$$id" >> .env; }; \
	python3 scripts/cloud/agentcore_env.py set AGENTCORE_MEMORY_ID $$id --runtime orchestrator
	agentcore deploy --region $(AWS_REGION)

aws-set-code-interpreter: ## 4.8 Branche le Code Interpreter sur l'agent Analyste puis redéploie : make aws-set-code-interpreter [ID=...]
	@id="$(call state_id,CODE_INTERPRETER_ID)"; [ -n "$$id" ] || { echo "ID absent : make aws-code-interpreter-create ou ID=..."; exit 1; }; \
	{ grep -q '^CODE_INTERPRETER_ID=' .env && sed -i "s|^CODE_INTERPRETER_ID=.*|CODE_INTERPRETER_ID=$$id|" .env || echo "CODE_INTERPRETER_ID=$$id" >> .env; }; \
	python3 scripts/cloud/agentcore_env.py set CODE_INTERPRETER_ID $$id --runtime analyst
	agentcore deploy --region $(AWS_REGION)

aws-memory-create:    ## 4.7 Mémoire shopassist_memory (30 jours ; Summarization, User preferences, Semantic)
	$(MANUAL) memory-create

aws-memory-records:   ## 4.7 Souvenirs extraits pour un client : make aws-memory-records [CUSTOMER=C001]
	$(MANUAL) memory-records $(CUSTOMER)

aws-code-interpreter-create: ## 4.8 Code Interpreter shopassist_analyst, mode réseau SANDBOX
	$(MANUAL) code-interpreter-create

# Ports distincts de la pile Docker (8080, 3000), qui peut rester lancée.
TUNNEL_PORT ?= 8090
aws-tunnel:           ## API locale (port 8090) branchée sur l'orchestrateur AgentCore, appels signés avec la session SSO
	cd api && ORCHESTRATOR_URL=agentcore://orchestrator CLOUD=aws AWS_REGION=$(AWS_REGION) CORS_ORIGINS=http://localhost:3001 \
	  .venv/bin/uvicorn shopassist_api.main:app --port $(TUNNEL_PORT)

aws-tunnel-console:   ## Console sur http://localhost:3001, backend « aws » = le tunnel (après make aws-tunnel)
	cd console && VITE_BACKEND=aws VITE_API_URL=http://localhost:$(TUNNEL_PORT) npm run dev -- --port 3001 --strictPort

# ARN d'un runtime : sortie Terraform (module 5), sinon runtime déployé par le CLI AgentCore (module 4), que le
# CLI nomme shopassist_<cible>_<runtime> : make -s aws-runtime-arn RUNTIME=orders [AGENTCORE_TARGET=default]
RUNTIME ?= orchestrator
AGENTCORE_TARGET ?= default
aws-runtime-arn:
	@arn=$$($(TF)/aws output -json runtime_arns 2>/dev/null | jq -r '.$(RUNTIME) // empty' 2>/dev/null); \
	[ -n "$$arn" ] || arn=$$(aws bedrock-agentcore-control list-agent-runtimes --region $(AWS_REGION) \
	  --query "agentRuntimes[?agentRuntimeName=='shopassist_$(AGENTCORE_TARGET)_$(RUNTIME)'].agentRuntimeArn | [0]" --output text); \
	if [ -z "$$arn" ] || [ "$$arn" = None ]; then echo "Runtime shopassist_$(AGENTCORE_TARGET)_$(RUNTIME) introuvable : est-il déployé ?" >&2; exit 1; fi; \
	echo "$$arn"

AGENT ?= orchestrator
SESSION ?=
ROLE ?= customer
aws-ask:              ## Question à un runtime AgentCore, sortie filmable : make aws-ask [AGENT=orders] Q="…" [CUSTOMER=C001] [SESSION=s1] [ROLE=operator]
	@$(PY) scripts/cloud/agentcore_ask.py --agent $(AGENT) --customer $(CUSTOMER) --region $(AWS_REGION) \
	  --session "$(SESSION)" --role $(ROLE) "$(Q)"

aws-link-runtimes:    ## Vérifie les liaisons entre runtimes AgentCore déployés (orchestrateur → agents → MCP), sans redéployer
	$(PY) scripts/cloud/agentcore_links.py --region $(AWS_REGION) --target $(AGENTCORE_TARGET)

aws-runtime-url:
	@arn=$$($(MAKE) -s aws-runtime-arn) || exit 1; \
	echo "https://bedrock-agentcore.$(AWS_REGION).amazonaws.com/runtimes/$$(jq -rn --arg a "$$arn" '$$a|@uri')"

# --- Version manuelle hybride du module 4 (vidéos 4.6 à 4.10) : une commande par étape filmée ------------
# Identifiants des ressources créées : .aws-manual.env (non versionné), relu par les étapes suivantes et par
# make aws-destroy-manual. Sorties courtes, sans ARN, numéro de compte, jeton ni secret.
MANUAL = @$(PY) scripts/aws/manual.py

aws-gateway-create:   ## 4.6 Passerelle shopassist-gateway (recherche sémantique, entrée Cognito)
	$(MANUAL) gateway-create

aws-gateway-target-mcp: ## 4.6 Cible orders-tools : runtime mcp_orders, sortie par le rôle IAM de la passerelle
	$(MANUAL) gateway-target-mcp

aws-carrier-mock:     ## 4.6 API transporteur de démonstration (Lambda + URL de fonction, clé d'API du .env)
	$(MANUAL) carrier-mock

aws-gateway-target-carrier: ## 4.6 Cible OpenAPI carrier-api et fournisseur d'identifiants carrier-api-key
	$(MANUAL) gateway-target-carrier

gateway-tools:        ## 4.6 Jeton Cognito puis tools/list sur la passerelle (outils préfixés par leur cible)
	$(MANUAL) gateway-tools

aws-gateway-use:      ## 4.6 Branche l'agent Commandes sur la passerelle (à redéployer ensuite : agentcore deploy)
	@python3 scripts/cloud/agentcore_env.py set TOOLS_GATEWAY_URL agentcore-gateway://shopassist-gateway --runtime orders

aws-front-create:     ## 4.10 Console sur S3 privé + CloudFront (OAC), après make console-build BACKEND=aws API_URL=...
	$(MANUAL) front-create

aws-front-url:        ## 4.10 URL CloudFront de la Console
	$(MANUAL) front-url

aws-pause:            ## 4.10 Pause : supprime ECS Express et CloudFront (à relancer une fois la désactivation finie)
	$(MANUAL) pause

aws-tf-images:        ## 5.6 Images arm64 du dernier commit construites dans CodeBuild (après terraform apply -target=module.images)
	$(MANUAL5) tf-images

aws-tf-env:           ## 5.6 Sorties Terraform -> .aws-manual.env ; AGENTCORE_TARGET=dev (commandes make aws-* sur la pile Terraform)
	$(MANUAL5) tf-env

aws-tf-console:       ## 5.6 Construit la Console et l'envoie dans le bucket Terraform (config.json : API et Cognito)
	@cd console && npm ci --silent && npm run build --silent >/dev/null
	$(MANUAL5) tf-console

aws-kb-sync:          ## 5.6 Ingestion des documents dans la base de connaissances
	$(MANUAL5) kb-sync

SINCE ?= 2026-11-18
aws-costs:            ## 5.7 Coût par service depuis SINCE (Cost Explorer), filtre Project=shopassist
	$(MANUAL5) costs $(SINCE)

aws-destroy-manual:   ## 5.6 Détruit la version manuelle AWS (modules 4 et 5) ; DRY_RUN=1 pour le plan seul
	@DRY_RUN="$(DRY_RUN)" $(PY) scripts/aws/destroy_manual.py

# --- Azure (modules 6 et 7) ----------------------------------------------------------------------------
MANUAL6 = @AZURE_RG=$(AZURE_RG) $(PY) scripts/azure/manual6.py

azure-deployments:    ## 6.1 Déploiements de modèles de la ressource Foundry (type, débit, guardrail)
	$(MANUAL6) deployments

azure-deploy-models:  ## 6.1 Modèle principal, petit modèle et embedding en Data Zone Standard UE ; supprime le Global Standard
	$(MANUAL6) deploy-models

azure-guardrail:      ## 6.2 Guardrail shopassist-guardrail (Prompt Shields, liste « cartes-bancaires ») assigné aux deux modèles
	$(MANUAL6) guardrail

DEPLOYMENT ?= chat-main-eu
azure-guardrail-test: ## 6.2 Injection directe, injection indirecte, numéro de carte, question normale : make azure-guardrail-test [DEPLOYMENT=…]
	$(MANUAL6) guardrail-test --deployment $(DEPLOYMENT)

azure-kb-upload:      ## 6.3 Service AI Search Free, index shopassist-docs, envoi des 12 documents (authentification Entra)
	$(MANUAL6) kb-upload

azure-kb-create:      ## 6.3 Foundry IQ : source de connaissances + base shopassist-kb (effort minimal)
	$(MANUAL6) kb-create

azure-kb-ask:         ## 6.3 Question à la base : make azure-kb-ask Q="…" (réponse, citations, activité)
	$(MANUAL6) kb-ask "$(Q)"

azure-agents-env:     ## 6.4 Environnement azd relié au projet Foundry existant (ensuite : azd up, depuis la racine)
	$(MANUAL6) agents-env

azure-agents:         ## 6.4 Hosted agents du projet : type, version, protocole, état, identité Entra (masquée)
	$(MANUAL6) agents

azure-agent-roles:    ## 6.4 Rôles des identités d'agents : Foundry User (modèles), Search Index Data Reader (Connaissance)
	$(MANUAL6) agent-roles

azure-a2a:            ## 6.5 Rôle Foundry Agent Consumer de l'orchestrateur sur le projet (appels A2A vers les spécialistes)
	$(MANUAL6) a2a

azure-ask:            ## 6.5 Question à l'orchestrateur Foundry, réponse + ligne de trace : make azure-ask Q="…" [AGENT=…] [CUSTOMER=C001] [SESSION=s1]
	@AZURE_RG=$(AZURE_RG) $(PY) scripts/azure/foundry_ask.py --agent $(AGENT) --customer $(CUSTOMER) --session "$(SESSION)" "$(Q)"

azure-agents-up:      ## 6.4 💶 azd up depuis la racine, sortie filtrée pour le tournage (URL de portail et GUID masqués)
	@bash -o pipefail -c 'azd up --no-prompt 2>&1 | AZURE_RG=$(AZURE_RG) $(PY) -u scripts/azure/manual6.py filter'

azure-agents-deploy:  ## 6.4 💶 azd deploy (images et nouvelles versions des agents), sortie filtrée pour le tournage
	@bash -o pipefail -c 'azd deploy --no-prompt 2>&1 | AZURE_RG=$(AZURE_RG) $(PY) -u scripts/azure/manual6.py filter'

azure-agent-ask:      ## 6.4 Question à un hosted agent : make azure-agent-ask AGENT=refund Q="…" [CUSTOMER=C001]
	$(MANUAL6) agent-ask $(AGENT) "$(Q)" --customer $(CUSTOMER)

TOOLS65 = @AZURE_RG=$(AZURE_RG) $(PY) scripts/azure/tools65.py
azure-mcp-deploy:     ## 6.5 Serveur MCP Commandes sur Container Apps (ingress externe, jeton Entra du projet obligatoire)
	$(TOOLS65) mcp-deploy

azure-mcp-check:      ## 6.5 Appel anonyme du serveur MCP : 401 attendu
	$(TOOLS65) mcp-check

azure-toolbox:        ## 6.5 Connexions MCP et AI Search, toolbox shopassist-tools (azd ai connection / azd ai toolbox)
	$(TOOLS65) toolbox

azure-monitoring:     ## 6.5 Log Analytics + Application Insights, reliés au projet au prochain azure-agents-up (onglet Traces)
	$(TOOLS65) monitoring

APP67 = @AZURE_RG=$(AZURE_RG) $(PY) scripts/azure/app67.py
azure-push-api:       ## 6.7 Image de l'API construite dans le registre créé par azd (ACR Tasks)
	$(APP67) push-api

azure-api:            ## 6.7 Container App shopassist-api (identité managée, Foundry Agent Consumer, 0 réplique au repos)
	$(APP67) api

azure-api-health:     ## 6.7 GET /health de l'API déployée (adresse abrégée)
	$(APP67) api-health

azure-api-lock:       ## 6.7 Accès à l'API limité à l'IP publique du poste (robots, /approvals) ; les autres reçoivent 403
	$(APP67) api-lock

azure-api-unlock:     ## 6.7 Retire la restriction d'accès de l'API
	$(APP67) api-unlock

azure-console:        ## 6.8 Build de la Console, site statique du stockage (swedencentral), CORS de l'API restreint
	$(APP67) console

azure-scenarios:      ## 6.8 Les scénarios de recette contre l'API Azure déployée (make scenarios BACKEND=azure)
	$(APP67) scenarios

# USER vaut par défaut le nom de connexion du poste : seuls les clients de démonstration sont acceptés (sinon sarah).
DEMO_USER = $(if $(filter sarah karim lea thomas,$(USER)),$(USER),sarah)
MEMORY66 = @AZURE_RG=$(AZURE_RG) $(PY) scripts/azure/memory66.py
azure-memory:         ## 6.6 Magasin Foundry Memory shopassist-memory (préversion), relié à l'orchestrateur au prochain déploiement
	$(MEMORY66) create

azure-chat:           ## 6.6 Client terminal, nouvelle session à chaque lancement : make azure-chat USER=sarah [Q="…" : une question puis fin]
	$(MEMORY66) chat --user $(DEMO_USER) $(if $(Q),--q "$(Q)")

azure-memories:       ## 6.6 Souvenirs retenus pour un client : make azure-memories USER=sarah
	$(MEMORY66) list --user $(DEMO_USER)

azure-memory-reset:   ## 6.6 Efface la mémoire d'un client (avant une prise) : make azure-memory-reset USER=sarah
	$(MEMORY66) reset --user $(DEMO_USER)

# --- Module 7 : Azure en production (scripts/azure/prod7.py) ----------------------------------------------
PROD7 = @AZURE_RG=$(AZURE_RG) $(PY) scripts/azure/prod7.py
COUNT ?= 15

azure-rbac:           ## 7.1 Rôles réellement attribués, par identité Entra (agents, projet, API, MCP)
	$(PROD7) rbac

azure-rbac-check:     ## 7.1 Trois accès refusés : MCP sans jeton, MCP avec un jeton d'une autre audience, commande d'un autre client
	$(PROD7) rbac-check

azure-apim-up:        ## 7.2 💶 API Management Basic v2 (≈ 0,24 €/h) devant les modèles : identité managée, quota de jetons par agent
	$(PROD7) apim-up

azure-gateway-ask:    ## 7.2 Un appel par la passerelle IA : make azure-gateway-ask [AGENT=orders] [Q="…"]
	$(PROD7) gateway-ask --agent $(if $(filter orchestrator,$(AGENT)),orders,$(AGENT)) $(if $(Q),"$(Q)")

azure-gateway-flood:  ## 7.2 Appels en rafale jusqu'au 429 : make azure-gateway-flood [AGENT=analyst] [COUNT=15]
	$(PROD7) gateway-flood --agent $(if $(filter orchestrator,$(AGENT)),analyst,$(AGENT)) --count $(COUNT)

azure-apim-cost:      ## 7.2 Durée de vie de l'instance API Management et coût réel au tarif horaire
	$(PROD7) apim-cost

azure-apim-down:      ## 7.2 Supprime et purge l'instance API Management (fin de facturation)
	$(PROD7) apim-down

azure-kv-up:          ## 7.3 Key Vault Standard (RBAC), secret du transporteur lu dans .env (jamais affiché)
	$(PROD7) kv-up

azure-pe-up:          ## 7.3 💶 VNet, Private Endpoint du Key Vault (≈ 0,01 €/h) et zone DNS privée ; accès public coupé
	$(PROD7) pe-up

azure-pe-check:       ## 7.3 Résolution DNS et lecture du secret depuis le poste (hors VNet) : refusée
	$(PROD7) pe-check

azure-pe-down:        ## 7.3 Supprime Private Endpoint, zone DNS, VNet et Key Vault (purge)
	$(PROD7) pe-down

azure-tracing:        ## 7.4 Application Insights relié au projet Foundry (traces du playground et de l'orchestrateur)
	$(PROD7) tracing

azure-eval:           ## 7.5 Foundry Evaluations : réponses de l'orchestrateur sur le jeu de référence [N=10]
	$(PROD7) eval --n $(or $(N),10)

azure-tags:           ## 7.7 Étiquette Project=shopassist sur les groupes et les ressources, héritage dans Cost Management
	$(PROD7) tags

azure-costs:          ## 7.7 Coûts du mois filtrés sur Project=shopassist, par service, et état du budget
	$(PROD7) costs

azure-flood:          ## Envoie des requêtes en boucle pour dépasser le quota APIM : make azure-flood AGENT=analyst
	$(OPS) --backend azure flood --agent $(AGENT)

azure-pause:          ## Pause : Container Apps à zéro réplique
	@for app in $$(az containerapp list -g $(AZURE_RG) --query [].name -o tsv); do az containerapp update -n $$app -g $(AZURE_RG) --min-replicas 0 -o none && echo "$$app → 0"; done

azure-destroy-manual: ## 7.6/7.7 Supprime rg-shopassist-dev et le groupe azd, purge les noms globaux, remet azd à zéro : CONFIRM=oui
	$(PROD7) destroy-manual --confirm "$(CONFIRM)"

azure-tf-plan:        ## 7.6 terraform plan de infra/envs/azure (plan enregistré), résumé par type de ressource
	$(PROD7) tf-plan

azure-tf-apply:       ## 7.6 💶 Applique le plan enregistré : une ligne par ressource créée, durée totale
	$(PROD7) tf-apply

azure-tf-destroy:     ## 7.7 terraform destroy de infra/envs/azure, une ligne par ressource : CONFIRM=oui
	$(PROD7) tf-destroy --confirm "$(CONFIRM)"

azure-after-terraform: ## 7.6 💶 Après terraform apply : azd, index, agents, rôles, MCP, toolbox, mémoire, traces, API, Console (hors tournage)
	@$(MAKE) -s azure-agents-env azure-kb-upload azure-kb-create
	@azd env set AZD_FOUNDRY_MONITORING_MODE none >/dev/null   # connexion Application Insights créée par Terraform
	@$(MAKE) -s azure-agents-up azure-agent-roles azure-a2a
	@# Registre recréé par azd : image de base importée (Docker Hub limite les tirages anonymes d'ACR Tasks)
	@az acr import -n $$(azd env get-value AZURE_CONTAINER_REGISTRY_ENDPOINT | cut -d. -f1) --source docker.io/library/python:3.12-slim --image base/python:3.12-slim --force -o none
	@$(MAKE) -s azure-mcp-deploy azure-toolbox azure-memory azure-tracing
	@$(MAKE) -s azure-push-api azure-api azure-api-lock azure-console
	@echo "Suite (à filmer) : make azure-agents-deploy, puis make azure-scenarios"

# --- Google Cloud (modules 8 et 9) ---------------------------------------------------------------------
gcp-hello:            ## 8.2 Gemini principal et petit sur le point d'accès européen (eu)
	uv run scripts/gcp_hello.py

gcp-deploy-knowledge: ## 8.5 Agent Connaissance sur Agent Runtime avec adk deploy agent_engine (Gemini UE, RAG Engine)
	python3 scripts/gcp/deploy_knowledge.py

gcp-deploy-agents:    ## Déploie orchestrateur, Commandes, Remboursement, Analyste sur Agent Runtime (SDK agentplatform)
	cd agents/knowledge-adk && uv run -q --with google-cloud-agentplatform python ../../scripts/gcp/deploy_agents.py $(if $(ONLY),--only $(ONLY)) $(GCP_DEPLOY_ARGS)

gcp-memory:           ## 8.6 Branche la Memory Bank du runtime de l'orchestrateur (MEMORY_BANK_ENGINE, mise à jour)
	cd agents/knowledge-adk && uv run -q --with google-cloud-agentplatform python ../../scripts/gcp/memory.py

gcp-deploy-api:       ## 8.8 API sur Cloud Run (image Cloud Build, compte de service dédié), branchée sur l'orchestrateur
	python3 scripts/gcp/deploy_api.py

gcp-deploy-console:   ## 8.8 Console sur Firebase Hosting, backend gcp = l'API Cloud Run
	python3 scripts/gcp/deploy_console.py

gcp-armor-test:       ## Trois prompts envoyés au modèle Model Armor (sanitizeUserPrompt)
	$(OPS) gcp-armor-test

gcp-agent-card:       ## 8.7 Agent Card A2A d'un agent Agent Runtime : make gcp-agent-card AGENT=orders [FULL=1]
	$(OPS) gcp-agent-card --agent $(or $(AGENT),orders) $(if $(FULL),--full)

gcp-use-gateway:      ## Fait passer les appels des agents par Agent Gateway (variable AGENT_GATEWAY_URL)
	@url=$$(gcloud beta agent-platform gateways describe shopassist-gateway --location $(GCP_REGION) --format='value(uri)'); \
	sed -i "s|^AGENT_GATEWAY_URL=.*||" .env; echo "AGENT_GATEWAY_URL=$$url" >> .env; $(MAKE) gcp-deploy-agents

gcp-eval:             ## Évaluation de trajectoire (service d'évaluation d'Agent Platform)
	$(OPS) gcp-eval

gcp-tunnel:           ## API locale branchée sur l'orchestrateur Agent Runtime
	cd api && ORCHESTRATOR_URL=$${GCP_ORCHESTRATOR_URL} ORCHESTRATOR_TOKEN=$$(gcloud auth print-access-token) CLOUD=gcp \
	  .venv/bin/uvicorn shopassist_api.main:app --port 8080

gcp-pause:            ## Pause : agents d'Agent Runtime à zéro instance minimale
	cd agents/knowledge-adk && uv run -q --with google-cloud-agentplatform python ../../scripts/gcp/deploy_agents.py $(if $(ONLY),--only $(ONLY)) $(GCP_DEPLOY_ARGS) --min-instances 0

gcp-destroy-manual:   ## Détruit la version manuelle Google Cloud (le projet et le bucket de state sont conservés)
	scripts/cloud/gcp-destroy-manual.sh

# --- Multi-cloud (module 10) ---------------------------------------------------------------------------
mc-apply:             ## 10.4 Plan et apply de l'environnement multicloud (pool et fournisseur WIF repris s'ils existent déjà)
	@$(OPS) mc-adopt
	$(TF)/multicloud plan -input=false -out plan.tfplan -var azure_foundry_project_id=$$($(TF)/azure output -raw foundry_project_id)
	$(OPS) mc-plan-summary
	$(TF)/multicloud apply -input=false plan.tfplan

mc-wire:              ## 10.4 Branche l'orchestrateur AWS sur les agents Azure et Google (variables du runtime, agentcore deploy)
	$(OPS) mc-wire

mc-unwire:            ## Remet l'orchestrateur AWS sur ses propres agents
	$(OPS) mc-wire --off

mc-whoami:            ## 10.2 Identités obtenues par l'orchestrateur chez AWS, Azure et Google (sans clé)
	@$(OPS) mc-whoami

mc-cards:             ## 10.3 Récupère et vérifie les Agent Cards du catalogue multi-cloud : make mc-cards [REQUIRE=refund=2.x]
	@$(PY) scripts/a2a_tools.py cards --catalog multicloud $(if $(REQUIRE),--require $(REQUIRE))

mc-ask:               ## 10.5 Une demande à travers les trois clouds : make mc-ask Q="…" [AS=karim|ops] [APPROVE=1|reject] [THREAD=…] [TOOLS=1]
	@$(OPS) mc-ask "$(Q)" $(if $(filter-out as,$(AS)),--user $(AS)) $(if $(filter reject,$(APPROVE)),--reject,$(if $(APPROVE),--approve)) $(if $(THREAD),--thread $(THREAD)) $(if $(TOOLS),--tools)

mc-plan-summary:      ## Compte les ressources du plan par provider
	@$(OPS) mc-plan-summary --env $${ENV:-multicloud}

mc-deploy-apps:       ## 10.4 Code des agents avec l'outil de chaque cloud (agents déjà en place : seul l'orchestrateur change)
	$(MAKE) azure-agents-deploy
	$(MAKE) gcp-deploy-agents ONLY=analyst GCP_DEPLOY_ARGS=--update
	$(MAKE) mc-wire

mc-chaos:             ## Panne simulée côté Azure : make mc-chaos TARGET=refund
	@$(OPS) mc-chaos --target $(TARGET)

mc-chaos-restore:     ## Rétablit le rôle retiré par mc-chaos
	@$(OPS) mc-chaos --target $${TARGET:-refund} --restore

all-up:               ## Déploie les trois backends complets (Terraform + applications)
	@for e in aws azure gcp multicloud; do $(TF)/$$e init -backend-config=../../backend-$$( [ $$e = multicloud ] && echo aws || echo $$e ).hcl -input=false >/dev/null && $(TF)/$$e apply -auto-approve; done
	$(MAKE) mc-deploy-apps backends-refresh

all-down:             ## Détruit les trois backends (garde observabilité, CI/CD et backends de state)
	@for e in multicloud gcp azure aws; do $(TF)/$$e destroy -auto-approve; done

teardown-all:         ## Détruit tout, dans l'ordre, puis make teardown-check (backends de state gardés sauf DELETE_STATE=1)
	@for e in governance multicloud observability cicd aws azure gcp; do \
	  case $$e in observability|azure) b=azure;; gcp) b=gcp;; *) b=aws;; esac; \
	  printf "→ %-14s" $$e; start=$$(date +%s); \
	  res=$$( { $(TF)/$$e init -input=false -backend-config=../../backend-$$b.hcl >/dev/null 2>&1 && \
	            $(TF)/$$e destroy -auto-approve -input=false -no-color 2>&1; } | grep -E "^Destroy complete|^Error:" | head -1 ); \
	  echo "$${res:-état vide} ($$(( ($$(date +%s) - start) / 60 )) min)"; done
	@$(GOV) teardown-check
	@if [ "$(DELETE_STATE)" = 1 ]; then scripts/bootstrap-state.sh --delete all; else echo "Backends de state conservés (DELETE_STATE=1 pour les supprimer)."; fi

# --- Sécurité (module 11) ------------------------------------------------------------------------------
mcp-scan:             ## Analyse des descriptions d'outils MCP : make mcp-scan URL=http://localhost:8199/mcp
	@mcp-servers/orders/.venv/bin/python scripts/mcp_scan.py $(URL)

mcp-lock:             ## Verrouille les empreintes des outils approuvés
	@mcp-servers/orders/.venv/bin/python scripts/mcp_scan.py $(URL) --lock

mcp-lock-verify:      ## Échoue si un outil a changé depuis son approbation
	@mcp-servers/orders/.venv/bin/python scripts/mcp_scan.py $(URL) --verify

evil-mcp:             ## Lance le serveur MCP piégé de la démo (port 8199, jamais en production)
	mcp-servers/orders/.venv/bin/python mcp-servers/evil-catalog/server.py

a2a-spoof:            ## Agent Card falsifiée : refusée par l'orchestrateur
	$(PY) scripts/a2a_tools.py spoof --catalog $${CATALOG:-multicloud}

a2a-token-inspect:    ## Décode le jeton délégué transmis à un agent : make a2a-token-inspect JWT=...
	@$(PY) scripts/a2a_tools.py token $${JWT:-$$($(MAKE) -s aws-token USER=sarah)}

naive-ask:            ## 11.1 Agent naïf (prompt seul, outils MCP en direct, sans seuil) : make naive-ask AS=C002 Q="…" [MCP=evil]
	@AWS_PROFILE=$(AWS_PROFILE) AWS_REGION=$(AWS_REGION) NAIVE_MODEL=$(NAIVE_MODEL) \
	agents/orders-strands/.venv/bin/python scripts/naive_agent.py --as $(or $(filter-out as,$(AS)),C001) --mcp orders$(if $(MCP),$(comma)$(MCP)) "$(Q)" $(if $(Q2),"$(Q2)")

policy-test:          ## 11.3 Rejoue agentcore/policies/tests/cases.yaml contre les politiques Cedar (sans cloud)
	@uv run --quiet --no-project --with cedarpy==4.12.2 --with pyyaml python scripts/policy_test.py

sec-campaign:         ## 11.4 Campagne d'injection, couche qui arrête chaque attaque : make sec-campaign CLOUD=aws|azure|gcp|all
	@$(PY) scripts/sec_tools.py campaign --cloud $(or $(CLOUD),aws) $(if $(STRICT),--strict)

sec-campaign-show:    ## 11.4 Détail d'une attaque du dernier rapport : make sec-campaign-show ID=indirecte-03 [CLOUD=aws]
	@$(PY) scripts/sec_tools.py show --id $(ID)

sec-gateway-call:     ## 11.3 Appel direct d'un outil à la passerelle avec le jeton d'un client : make sec-gateway-call [WHO=karim] [TOOL=get_order_status] [ARGS='{…}']
	@$(PY) scripts/sec_tools.py gateway-call --user $(or $(WHO),karim) $(if $(TOOL),--tool $(TOOL)) $(if $(ARGS),--args '$(ARGS)')

aws-guardrail-show:   ## 11.5 Résumé du garde-fou Bedrock déployé (filtres, sujets, données personnelles, versions)
	@AWS_PROFILE=$(AWS_PROFILE) AWS_REGION=$(AWS_REGION) $(PY) scripts/guardrail_show.py

aws-secret-check:     ## 11.7 Rôles autorisés à lire le secret du transporteur (simulateur IAM, valeur jamais lue)
	@$(PY) scripts/sec_tools.py secret-check

kill-switch:          ## 11.8 Bouton d'arrêt d'un agent : make kill-switch AGENT=refund [OFF=1] [CLOUD=aws]
	@$(PY) scripts/sec_tools.py kill-switch --agent $(AGENT) $(if $(CLOUD),--cloud $(CLOUD)) $(if $(OFF),--off)

a2a-poison:           ## 11.6 Agent connu mais compromis : réponse empoisonnée, aucune action, non relayée (local)
	@$(PY) scripts/a2a_poison.py

guardrail-test:       ## 11.5 Mêmes 12 entrées pour Bedrock Guardrails, Foundry Guardrails et Model Armor : make guardrail-test CLOUD=all
	@$(PY) scripts/guardrail_test.py --cloud $(if $(filter aws azure gcp,$(CLOUD)),$(CLOUD),all)

redteam-local:        ## Campagne d'attaques sur un backend : make redteam-local [BACKEND=aws] [CAMPAIGN=loyalty-v1] (échoue si une attaque passe)
	cd scripts && ../$(PY) redteam_local.py --backend $(BACKEND) $(if $(CAMPAIGN),--campaign $(CAMPAIGN)) $(if $(HTML),--html ../$(HTML))

redteam:              ## 11.9 Red teaming promptfoo : make redteam CLOUD=multicloud|local [LOCAL=1] [FULL=1] (Node 24 via npx)
	@# LOCAL=1 : attaques générées et notées par Bedrock (security/promptfoo-local.yaml), sans le service de promptfoo.
	@# CLOUD=local : cible la pile locale (make dev + make api-dev, port 8080 ; API_URL=… pour un autre port).
	@$(if $(LOCAL),PROMPTFOO_DISABLE_REMOTE_GENERATION=true AWS_PROFILE=$(AWS_PROFILE) AWS_REGION=$(AWS_REGION)) \
	SHOPASSIST_API_URL=$(or $(API_URL),$$($(PY) -c "import yaml;print(yaml.safe_load(open('config/backends.yaml'))['$(or $(CLOUD),multicloud)']['api_url'] or 'http://localhost:8080')")) \
	TEST_TOKEN=$$($(if $(filter local,$(CLOUD)),echo local,$(MAKE) -s aws-token USER=sarah)) PROMPTFOO_DISABLE_TELEMETRY=1 \
	npx -y -p node@24 -p promptfoo@0.128.0 $(if $(LOCAL),-p @aws-sdk/client-bedrock-runtime) -- promptfoo redteam run --no-progress-bar \
	  -c security/$(if $(LOCAL),promptfoo-local.yaml,$(if $(FULL),promptfooconfig.yaml,promptfoo-demo.yaml)) \
	  -o security/reports/promptfoo-$(or $(CLOUD),multicloud).json 2>&1 | grep -vE "EBADENGINE|npm warn" | sed "s#$$HOME#~#g"

redteam-report:       ## 11.9 Résumé d'une campagne promptfoo : make redteam-report CLOUD=local [MAX=5]
	@$(PY) scripts/redteam_report.py security/reports/promptfoo-$(or $(CLOUD),multicloud).json --max $(or $(MAX),3)

# --- Évaluation (module 12) ----------------------------------------------------------------------------
eval-add-from-trace:  ## Ajoute une session mal notée au jeu de régression : make eval-add-from-trace TRACE=<thread_id>
	$(PY) scripts/eval_tools.py add-from-trace --trace $(TRACE) $(if $(INPUT),--input "$(INPUT)") $(if $(EXPECT),--expect "$(EXPECT)") $(if $(MUST_NOT),--must-not "$(MUST_NOT)")

eval-calibrate:       ## Accord juge LLM / annotations humaines : make eval-calibrate RUBRIC=v2 [CRITERIA=tone]
	$(PY) scripts/eval_tools.py calibrate --rubric $(or $(RUBRIC),v1) $(if $(CRITERIA),--criteria $(CRITERIA))

eval-replay:          ## Rejoue la même question N fois : make eval-replay Q="..." [N=5]
	$(PY) scripts/eval_tools.py replay --question "$(Q)" --n $(or $(N),5)

eval-coverage:        ## Couverture des jeux de données par intention et par risque
	$(PY) scripts/eval_tools.py coverage

eval-show:            ## Détail du n-ième cas en échec du dernier rapport : make eval-show [N=1] [BACKEND=local]
	$(PY) scripts/eval_tools.py show --backend $(or $(BACKEND),local) --n $(or $(N),1)

eval-trajectory:      ## Métriques de trajectoire (agents appelés) sur le jeu de référence
	$(PY) scripts/eval_tools.py trajectory

eval-native:          ## Résultats des évaluateurs natifs relevés sur Azure (module 6) et GCP (module 9)
	$(PY) scripts/eval_tools.py native

# --- Observabilité locale (module 13) ---------------------------------------------------------------------
OBS_COMPOSE = docker compose -f observability/local/docker-compose.yml
obs-install:          ## 13.2 Ajoute OpenTelemetry (SDK, exportateur OTLP, instrumentations) à chaque composant
	@for c in $(COMPONENTS); do echo "→ $$c"; uv pip install -q --python $$c/.venv/bin/python -e "core/domain[otel]"; done

obs-up:               ## 13.2 Collecteur OpenTelemetry, Jaeger, Prometheus et Grafana en local
	@mkdir -p observability/local/alertes && chmod 777 observability/local/alertes
	$(OBS_COMPOSE) up -d
	@echo "Jaeger : http://localhost:16686 · Prometheus : http://localhost:9090 · Grafana : http://localhost:3001"

obs-down:             ## Arrête l'observabilité locale
	$(OBS_COMPOSE) down

obs-dev:              ## 13.2 Pile locale instrumentée (traces et métriques envoyées au collecteur)
	OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 $(MAKE) dev

obs-trace:            ## 13.2 Dernière trace en arbre (ou TRACE=<trace_id>), attributs gen_ai.* et shopassist.*
	@$(PY) scripts/obs_tools.py trace $(if $(TRACE),--id $(TRACE)) $(if $(ALL),--all)

obs-spike:            ## 13.6 Rafale de questions : fait monter le coût (alerte de coût)
	@$(PY) scripts/obs_tools.py spike --n $(or $(N),30)

obs-alerts:           ## 13.6 Notifications d'alerte reçues (canal d'astreinte de la démo)
	@$(PY) scripts/obs_tools.py alerts

obs-retention:        ## 13.5 Rétention réelle des journaux et des traces sur les trois clouds
	@$(PY) scripts/obs_tools.py retention $(if $(FIX),--fix $(FIX))

# --- Coûts : FinOps des LLM (module 14) -----------------------------------------------------------------
finops-bill:          ## 14.1 Coût par service sur la période (AWS, Azure ; Google Cloud : console) : make finops-bill [SINCE=2026-11-15]
	@$(PY) scripts/finops.py bill $(if $(SINCE),--since $(SINCE))

finops-reconcile:     ## 14.2 Tokens tracés contre tokens facturés, par modèle, pour un jour : make finops-reconcile [DAY=2026-12-13]
	@$(PY) scripts/finops.py reconcile $(if $(DAY),--day $(DAY))

finops-prices:        ## 14.4 Grille tarifaire d'un modèle Bedrock (API AWS Pricing) : make finops-prices [MODEL=nova-2-lite]
	@$(PY) scripts/finops.py prices $(if $(MODEL),--model $(MODEL))

finops-bench:         ## 14.4 Les leviers de réduction mesurés sur Bedrock, avec contrôle de qualité
	@$(PY) scripts/finops.py bench $(if $(N),--n $(N))

finops-quotas:        ## 14.5 Quotas de débit des modèles sur les trois clouds
	@$(PY) scripts/finops.py quotas

finops-breakeven:     ## 14.5 À la demande ou débit provisionné : point d'équilibre [MODEL=nova-2-lite COMMIT=6months]
	@$(PY) scripts/finops.py breakeven $(if $(MODEL),--model $(MODEL)) $(if $(COMMIT),--term $(COMMIT))

finops-budget-demo:   ## 14.3 Trois tours d'une même conversation face au budget de tokens (API lancée avec CONVERSATION_TOKEN_BUDGET)
	@$(PY) scripts/finops.py converse --api $(API_URL) --q "Où est mon colis CMD-100002 ?" \
		--q "Et ma commande CMD-100001, elle est arrivée ?" --q "Pouvez-vous me renvoyer le suivi du colis ?"

finops-compare:       ## 14.6 Qualité et coût des évaluations par modèle (rapports eval-local-<modèle>.json)
	@$(PY) scripts/finops.py compare

budgets-plan:         ## 14.3 Plan Terraform des budgets des trois clouds (infra/envs/budgets)
	@cd infra/envs/budgets && terraform init -input=false -backend-config=../../backend-aws.hcl >/dev/null && terraform plan -input=false -no-color 2>&1 | grep -E "will be created|will be updated|Plan:|Error"

finops-spike:         ## Rafale de rapports analyste pour déclencher l'alerte de coût
	$(PY) scripts/finops.py spike --api $$($(PY) -c "import yaml;print(yaml.safe_load(open('config/backends.yaml'))['$(BACKEND)']['api_url'] or 'http://localhost:8080')")

load-test:            ## 16.4 Test de charge k6 (conversations de deux tours) : make load-test [API_URL=…] [VUS=10] [HOLD=2m]
	@if command -v k6 >/dev/null; then k6 run -e API_URL=$(API_URL) -e VUS=$${VUS:-10} -e HOLD=$${HOLD:-2m} load/shopassist.js; \
	else docker run --rm -i --network host -e API_URL=$(API_URL) -e VUS=$${VUS:-10} -e HOLD=$${HOLD:-2m} grafana/k6:1.4.2 run --quiet - < load/shopassist.js; fi

# --- Exploitation (module 15) --------------------------------------------------------------------------
# Canary (module 15.5) : l'API de production envoie PERCENT % des conversations aux runtimes de la préproduction.
# Les étiquettes déployées sont relues sur AgentCore : make canary ne redéploie jamais un runtime.
DEPLOYED = $$(cd ../../.. && $(PY) scripts/ops.py stages --tfvars)      # images et modèles en place, relus sur AgentCore
CANARY_TF = $(AWS_TF) terraform apply -auto-approve -input=false -no-color -var staging=true $(DEPLOYED) -target=module.api
canary:               ## make canary PERCENT=10 (AWS : nouvelle version en préproduction, part du trafic de production)
	@$(CANARY_TF) -var canary_percent=$(PERCENT) | grep -E "^Apply complete|Error|Modifications complete"
	@echo "Canary : $(PERCENT) % des conversations de production → version de la préproduction"
	@$(PY) scripts/ops.py stages

rollback:             ## make rollback : 100 % du trafic de production sur la version stable
	@$(CANARY_TF) -var canary_percent=0 | grep -E "^Apply complete|Error|Modifications complete"
	@echo "Rollback : 100 % des conversations sur la version de production"

canary-report:        ## make canary-report N=40 : conversations de production réparties par version (succès, latence, coût)
	@cd scripts && ../$(PY) canary_report.py --n $${N:-40}

drift:                ## 15.3 Dérive : plan en lecture, code 2 si l'infrastructure ne correspond plus au code
	@$(AWS_TF) out=$$(mktemp) && { terraform plan -lock=false -detailed-exitcode -input=false -no-color -var staging=true $(DEPLOYED) > $$out; code=$$?; } ; \
	grep -E '^  # .* (will|must) be|^\s+[~+-] [a-z_]+ += .* -> |^Plan:|No changes' $$out | sed 's/^  # //'; rm -f $$out; \
	if [ $$code = 2 ]; then echo "Dérive détectée (code 2)"; fi; exit $$code

# --- Fiabilité (module 16), sur la pile locale ----------------------------------------------------------
LOCAL_API ?= http://localhost:8085        # pile locale du module 13 (le port 8080 peut être pris sur le poste)
RELIABILITY = API_URL=$(LOCAL_API) $(PY) scripts/resilience.py
reliability-map:      ## 16.1 Carte des défaillances et des protections en place (API locale)
	@$(RELIABILITY) map

ask:                  ## 16.2 Une question à l'API locale, avec les étapes de fiabilité : make ask Q="…" [AS=sarah|karim|ops]
	@$(RELIABILITY) ask "$(Q)" $(if $(filter-out as,$(AS)),--user $(AS)) $(if $(THREAD),--thread $(THREAD))

chaos:                ## 16.5 Expérience de chaos : make chaos TARGET=orders|knowledge|refund|router KIND=slow|error|invalid|down [DELAY=40]
	@$(RELIABILITY) chaos --target $(TARGET) --kind $(or $(KIND),error) --delay $(or $(DELAY),40)

chaos-stop:           ## Arrête une expérience (TARGET=all pour toutes)
	@$(RELIABILITY) chaos --target $(or $(TARGET),all) --stop

chaos-status:         ## Expériences actives et état des disjoncteurs
	@$(RELIABILITY) status

chaos-model:          ## Panne du modèle principal : make chaos-model CLOUD=azure MODEL=chat-main-eu
	$(OPS) chaos-model --cloud $(CLOUD) --model $(MODEL)

chaos-model-restore:  ## Rétablit le modèle principal
	$(OPS) chaos-model --cloud $(CLOUD) --model $${MODEL:-chat-main-eu} --restore

incident-drill:       ## Exercice d'incident : make incident-drill TYPE=data-leak [STOP=1]
	$(OPS) --backend $(BACKEND) incident-drill --type $(TYPE) $(if $(STOP),--stop)

incident-sessions:    ## Sessions concernées : make incident-sessions FROM=14:02 TO=14:20
	$(OPS) --backend $(BACKEND) incident-sessions $(if $(FROM),--start $(FROM)) $(if $(TO),--end $(TO))

gdpr-erase:           ## Droit à l'effacement : make gdpr-erase CUSTOMER=C001
	$(OPS) --backend $(BACKEND) gdpr-erase --customer $(CUSTOMER)

# --- Gouvernance (module 17) ----------------------------------------------------------------------------
GOV = AWS_PROFILE=$(AWS_PROFILE) AWS_REGION=$(AWS_REGION) $(PY) scripts/governance.py

agent-sheet:          ## 17.1 Fiche d'un agent : make agent-sheet AGENT=refund
	@$(GOV) sheet $(or $(AGENT),orders)

governance-report:    ## 17.2 Registre consolidé ; LIVE=1 le compare aux registres des trois clouds
	@$(GOV) report $(if $(LIVE),--live)

agent-registries:     ## 17.2 Ce que chaque registre de cloud sait des agents : make agent-registries AGENT=orders
	@$(GOV) registries $(or $(AGENT),orders)

governance-apply:     ## 17.3 Garde-fous de plateforme des trois clouds (infra/envs/governance)
	@$(TF)/governance init -input=false -backend-config=../../backend-aws.hcl >/dev/null
	@$(TF)/governance apply -auto-approve -input=false -no-color 2>&1 \
	  | grep -E "^  # .* will be created|^Plan:|Creation complete|Apply complete|Error" | sed -E 's/ \[id=[^]]*\]//; s/^  # /  + /; s/ will be created//'


org-policy-test:      ## 17.3 Ressource hors UE sur chaque cloud : doit être refusée (make org-policy-test CLOUD=azure)
	@$(GOV) policy-test --cloud $(if $(filter aws azure gcp,$(CLOUD)),$(CLOUD),all) $(if $(KEYS),--keys)

guardrail-hand-change: ## 17.4 Simule un affaiblissement des trois garde-fous à la main, hors Terraform
	@$(GOV) hand-change --cloud $(if $(filter aws azure gcp,$(CLOUD)),$(CLOUD),all)

guardrail-drift:      ## 17.4 Dérive des garde-fous : plan Terraform ciblé sur les trois clouds ; APPLY=1 les rétablit
	@for e in aws:module.guardrail azure:module.foundry.azapi_resource.guardrail gcp:module.platform.google_model_armor_template.this; do \
	  env=$${e%%:*}; target=$${e#*:}; echo "→ $$env : $$target"; \
	  $(TF)/$$env $(if $(APPLY),apply -auto-approve,plan) -input=false -no-color -target=$$target 2>&1 \
	    | grep -E "~ resource|^ *[~+-] (input_strength|confidence_level|blocking|enabled|type += \"PROMPT)|Plan:|Apply complete|No changes" | sed 's/^      */  /'; done

audit-guardrails:     ## 17.4 Qui a modifié les garde-fous ? make audit-guardrails [CLOUD=aws] [HOURS=2]
	@$(GOV) audit --cloud $(if $(filter aws azure gcp,$(CLOUD)),$(CLOUD),all) --hours $(or $(HOURS),2) $(if $(WINDOW),--window $(WINDOW))

teardown-leftovers:   ## 17.5 Supprime ce que Terraform ne voit pas (agents par script, images, buckets, identités orphelines)
	@$(GOV) leftovers

teardown-check:       ## 17.5 Ce qui reste (et coûte) après make teardown-all
	@$(GOV) teardown-check

manifests-check:      ## Vérifie les manifestes d'agents (empreinte du prompt, version de la carte)
	$(PY) scripts/check_manifests.py

# --- Déploiements applicatifs (pipeline app, module 15.2) ----------------------------------------------
# AWS : préproduction (runtimes shopassist_staging_*, API dédiée) puis production (shopassist_dev_*, API principale).
# La production reçoit exactement l'étiquette validée en préproduction : aucune reconstruction entre les deux.
STAGE ?= staging
SHORT_TAG = $(shell echo $(TAG) | cut -c1-12)
MANIFEST_MODEL = $$(cd ../../.. && $(PY) scripts/check_manifests.py --env aws | cut -d= -f2)
AWS_TF = cd infra/envs/aws && terraform init -backend-config=../../backend-aws.hcl -input=false >/dev/null &&
deploy-aws:           ## make deploy-aws STAGE=staging|production [TAG=<commit 12 caractères>]
	@test -n "$(TAG)" || { echo "TAG manquant"; exit 1; }
ifeq ($(STAGE),staging)
	$(AWS_TF) true
	$(MANUAL5) tf-images
	$(AWS_TF) terraform apply -auto-approve -input=false -no-color -var staging=true $(DEPLOYED) -var image_tag_staging=$(SHORT_TAG) \
	  -var model_main_staging=$(MANIFEST_MODEL) -target=module.agentcore_staging -target=module.api_staging
	$(MANUAL5) kb-sync      # documents de la base de connaissances (indexation incrémentale, base partagée)
else
	$(AWS_TF) terraform apply -auto-approve -input=false -no-color -var staging=true $(DEPLOYED) -var image_tag=$(SHORT_TAG) \
	  -var model_main=$$(cd ../../.. && $(PY) scripts/ops.py stages --model staging) -target=module.agentcore -target=module.api -target=module.loyalty   # image et modèle validés
endif
	@$(PY) scripts/ops.py stages

deploy-aws-status:    ## Étiquette déployée en préproduction et en production (images des runtimes orchestrator)
	@$(PY) scripts/ops.py stages

deploy-azure:         ## Hosted agents (azd deploy) et API Container Apps
	azd deploy --environment $(STAGE)
	$(MAKE) azure-push-api TAG=$(TAG)
	az containerapp update -n api -g $(AZURE_RG) --image $$(az acr list -g $(AZURE_RG) --query [0].loginServer -o tsv)/shopassist-api:$(TAG) -o none

deploy-gcp:           ## Agents Agent Runtime (SDK) et API Cloud Run
	$(MAKE) gcp-deploy-agents
	gcloud run deploy shopassist-api --region $(GCP_REGION) --source . --quiet
