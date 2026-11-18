# Commandes cloud utilisées dans les vidéos (modules 4 à 16). Inclus par le Makefile.
# Les valeurs viennent du fichier .env (copié depuis .env.example) ou des sorties Terraform.
-include .env
export $(shell [ -f .env ] && sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' .env)

AWS_REGION ?= eu-central-1
AZURE_RG ?= rg-shopassist
AZURE_LOCATION ?= swedencentral
GCP_REGION ?= europe-west1
TAG ?= 1
OPS = $(PY) scripts/ops.py
TF = terraform -chdir=infra/envs
AWS_ACCOUNT = $$(aws sts get-caller-identity --query Account --output text)
ECR = $(AWS_ACCOUNT).dkr.ecr.$(AWS_REGION).amazonaws.com
CUSTOMER ?= C001

.PHONY: check-tools bootstrap-state infra-check backends-refresh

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

aws-push-api:         ## Construit et pousse l'image de l'API dans ECR, affiche son URI
	aws ecr describe-repositories --repository-names shopassist-api >/dev/null 2>&1 || aws ecr create-repository --repository-name shopassist-api >/dev/null
	aws ecr get-login-password --region $(AWS_REGION) | docker login --username AWS --password-stdin $(ECR)
	docker buildx build --platform linux/arm64 -f api/Dockerfile -t $(ECR)/shopassist-api:$(TAG) --push .
	@echo "Image : $(ECR)/shopassist-api:$(TAG)"

aws-cognito-info:     ## URL de découverte et client de l'annuaire Cognito des clients
	@pool=$${COGNITO_USER_POOL_ID:-$$($(TF)/aws output -raw cognito_user_pool_id)}; \
	echo "Discovery URL : https://cognito-idp.$(AWS_REGION).amazonaws.com/$$pool/.well-known/openid-configuration"; \
	echo "Client ID     : $${COGNITO_CLIENT_ID:-$$($(TF)/aws output -raw cognito_client_id)}"

aws-token:            ## Jeton d'un client de test : make -s aws-token USER=sarah
	@aws cognito-idp initiate-auth --auth-flow USER_PASSWORD_AUTH --client-id $${COGNITO_CLIENT_ID} \
	  --auth-parameters USERNAME=$(USER),PASSWORD=$${TEST_PASSWORD} --query AuthenticationResult.AccessToken --output text

aws-invoke-raw:       ## Appel HTTPS direct de l'orchestrateur AgentCore : make aws-invoke-raw [TOKEN=...]
	@arn=$$($(TF)/aws output -json runtime_arns | jq -r .orchestrator); enc=$$(jq -rn --arg a "$$arn" '$$a|@uri'); \
	curl -s -w '\nHTTP %{http_code}\n' -X POST "https://bedrock-agentcore.$(AWS_REGION).amazonaws.com/runtimes/$$enc/invocations?qualifier=DEFAULT" \
	  -H "Content-Type: application/json" $${TOKEN:+-H "Authorization: Bearer $$TOKEN"} \
	  -H "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id: demo-$$(date +%s)-0000000000000000000000" \
	  -d '{"customer_id":"C001","question":"Où en est ma commande CMD-100001 ?"}'

aws-set-memory:       ## Enregistre l'ID de la mémoire AgentCore créée dans la console : make aws-set-memory ID=...
	@grep -q '^AGENTCORE_MEMORY_ID=' .env && sed -i 's|^AGENTCORE_MEMORY_ID=.*|AGENTCORE_MEMORY_ID=$(ID)|' .env || echo 'AGENTCORE_MEMORY_ID=$(ID)' >> .env
	agentcore deploy --env AGENTCORE_MEMORY_ID=$(ID)

aws-set-code-interpreter: ## Enregistre l'ID du Code Interpreter : make aws-set-code-interpreter ID=...
	@grep -q '^CODE_INTERPRETER_ID=' .env && sed -i 's|^CODE_INTERPRETER_ID=.*|CODE_INTERPRETER_ID=$(ID)|' .env || echo 'CODE_INTERPRETER_ID=$(ID)' >> .env
	agentcore deploy --env CODE_INTERPRETER_ID=$(ID)

aws-tunnel:           ## API locale branchée sur l'orchestrateur AgentCore (Console sur http://localhost:3000)
	cd api && ORCHESTRATOR_URL=$$(cd .. && $(MAKE) -s aws-runtime-url) ORCHESTRATOR_TOKEN=$$(cd .. && $(MAKE) -s aws-token USER=sarah) CLOUD=aws \
	  .venv/bin/uvicorn shopassist_api.main:app --port 8080

aws-runtime-url:
	@arn=$$($(TF)/aws output -json runtime_arns | jq -r .orchestrator); \
	echo "https://bedrock-agentcore.$(AWS_REGION).amazonaws.com/runtimes/$$(jq -rn --arg a "$$arn" '$$a|@uri')"

gateway-tools:        ## Liste des outils exposés par AgentCore Gateway : make gateway-tools GATEWAY_URL=...
	$(OPS) gateway-tools --url $(GATEWAY_URL)

aws-pause:            ## Pause : supprime ECS Express et CloudFront (les runtimes ne coûtent rien au repos)
	-aws ecs delete-express-gateway-service --service-arn $$(aws ecs list-services --cluster default --query "serviceArns[?contains(@,'shopassist-api')]|[0]" --output text)
	@echo "Distribution CloudFront : la désactiver dans la console (module 4.10) ou via make aws-destroy-manual."

aws-destroy-manual:   ## Détruit la version manuelle AWS (pile du CLI AgentCore + ressources console listées)
	scripts/cloud/aws-destroy-manual.sh

# --- Azure (modules 6 et 7) ----------------------------------------------------------------------------
azure-kb-upload:      ## Compte de stockage + conteneur knowledge, envoi des 12 documents
	scripts/cloud/azure-kb-upload.sh

azure-mcp-deploy:     ## Serveur MCP Commandes sur Container Apps (ingress interne)
	az containerapp up -n orders-mcp -g $(AZURE_RG) -l $(AZURE_LOCATION) --source mcp-servers/orders --ingress internal --target-port 8100 \
	  --env-vars STRICT_IDENTITY=true

azure-push-api:       ## Image de l'API dans le registre créé par azd
	acr=$$(az acr list -g $(AZURE_RG) --query [0].name -o tsv); az acr build -r $$acr -t shopassist-api:$(TAG) -f api/Dockerfile .

azure-chat:           ## Client terminal pour tester la mémoire : make azure-chat USER=sarah
	$(OPS) --backend azure chat --user $(USER)

azure-flood:          ## Envoie des requêtes en boucle pour dépasser le quota APIM : make azure-flood AGENT=analyst
	$(OPS) --backend azure flood --agent $(AGENT)

azure-pause:          ## Pause : Container Apps à zéro réplique
	@for app in $$(az containerapp list -g $(AZURE_RG) --query [].name -o tsv); do az containerapp update -n $$app -g $(AZURE_RG) --min-replicas 0 -o none && echo "$$app → 0"; done

azure-destroy-manual: ## Détruit la version manuelle Azure (azd down + groupe de ressources)
	azd down --purge --force
	az group delete -n $(AZURE_RG) --yes --no-wait

# --- Google Cloud (modules 8 et 9) ---------------------------------------------------------------------
gcp-deploy-agents:    ## Déploie orchestrateur, Commandes, Remboursement, Analyste sur Agent Runtime (SDK agentplatform)
	agents/knowledge-adk/.venv/bin/python scripts/gcp/deploy_agents.py

gcp-armor-test:       ## Trois prompts envoyés au modèle Model Armor (sanitizeUserPrompt)
	$(OPS) gcp-armor-test

gcp-agent-card:       ## Agent Card d'un agent Agent Runtime : make gcp-agent-card AGENT=knowledge
	$(OPS) gcp-agent-card --agent $(AGENT)

gcp-use-gateway:      ## Fait passer les appels des agents par Agent Gateway (variable AGENT_GATEWAY_URL)
	@url=$$(gcloud beta agent-platform gateways describe shopassist-gateway --location $(GCP_REGION) --format='value(uri)'); \
	sed -i "s|^AGENT_GATEWAY_URL=.*||" .env; echo "AGENT_GATEWAY_URL=$$url" >> .env; $(MAKE) gcp-deploy-agents

gcp-eval:             ## Évaluation de trajectoire (service d'évaluation d'Agent Platform)
	$(OPS) gcp-eval

gcp-tunnel:           ## API locale branchée sur l'orchestrateur Agent Runtime
	cd api && ORCHESTRATOR_URL=$${GCP_ORCHESTRATOR_URL} ORCHESTRATOR_TOKEN=$$(gcloud auth print-access-token) CLOUD=gcp \
	  .venv/bin/uvicorn shopassist_api.main:app --port 8080

gcp-pause:            ## Pause : agents d'Agent Runtime à zéro instance minimale
	agents/knowledge-adk/.venv/bin/python scripts/gcp/deploy_agents.py --min-instances 0

gcp-destroy-manual:   ## Détruit la version manuelle Google Cloud (le projet et le bucket de state sont conservés)
	scripts/cloud/gcp-destroy-manual.sh

# --- Multi-cloud (module 10) ---------------------------------------------------------------------------
mc-whoami:            ## Identités obtenues par l'orchestrateur chez AWS, Azure et Google (sans clé)
	$(OPS) mc-whoami

mc-cards:             ## Récupère et vérifie les Agent Cards du catalogue multi-cloud
	$(PY) scripts/a2a_tools.py cards --catalog multicloud

mc-plan-summary:      ## Compte les ressources du plan par provider
	$(OPS) mc-plan-summary --env $${ENV:-multicloud}

mc-deploy-apps:       ## Déploie les applications sur les trois clouds (agentcore, azd, adk + SDK)
	cd infra/aws-agents && agentcore deploy
	cd infra/azure-agents && azd deploy
	$(MAKE) gcp-deploy-agents

mc-chaos:             ## Panne simulée côté Azure : make mc-chaos TARGET=refund
	$(OPS) mc-chaos --target $(TARGET)

mc-chaos-restore:     ## Rétablit le rôle retiré par mc-chaos
	$(OPS) mc-chaos --target $${TARGET:-refund} --restore

all-up:               ## Déploie les trois backends complets (Terraform + applications)
	@for e in aws azure gcp multicloud; do $(TF)/$$e init -backend-config=../../backend-$$( [ $$e = multicloud ] && echo aws || echo $$e ).hcl -input=false >/dev/null && $(TF)/$$e apply -auto-approve; done
	$(MAKE) mc-deploy-apps backends-refresh

all-down:             ## Détruit les trois backends (garde observabilité, CI/CD et backends de state)
	@for e in multicloud gcp azure aws; do $(TF)/$$e destroy -auto-approve; done

teardown-all:         ## Détruit tout, dans l'ordre (question finale sur les backends de state)
	@for e in multicloud observability cicd aws azure gcp; do echo "→ $$e"; $(TF)/$$e destroy -auto-approve || exit 1; done
	@read -p "Supprimer aussi les backends de state ? (o/N) " r; [ "$$r" = o ] && scripts/bootstrap-state.sh --delete all || echo "Backends conservés."

# --- Sécurité (module 11) ------------------------------------------------------------------------------
mcp-scan:             ## Analyse des descriptions d'outils MCP : make mcp-scan URL=http://localhost:8199/mcp
	mcp-servers/orders/.venv/bin/python scripts/mcp_scan.py $(URL)

mcp-lock:             ## Verrouille les empreintes des outils approuvés
	mcp-servers/orders/.venv/bin/python scripts/mcp_scan.py $(URL) --lock

mcp-lock-verify:      ## Échoue si un outil a changé depuis son approbation
	mcp-servers/orders/.venv/bin/python scripts/mcp_scan.py $(URL) --verify

evil-mcp:             ## Lance le serveur MCP piégé de la démo (port 8199, jamais en production)
	mcp-servers/orders/.venv/bin/python mcp-servers/evil-catalog/server.py

a2a-spoof:            ## Agent Card falsifiée : refusée par l'orchestrateur
	$(PY) scripts/a2a_tools.py spoof --catalog $${CATALOG:-multicloud}

a2a-token-inspect:    ## Décode le jeton délégué transmis à un agent : make a2a-token-inspect JWT=...
	$(PY) scripts/a2a_tools.py token $${JWT:-$$($(MAKE) -s aws-token USER=sarah)}

redteam-local:        ## Campagne prompt-injection-v3 sur la pile locale (échoue si une attaque passe)
	cd scripts && ../$(PY) redteam_local.py --backend $(BACKEND) $(if $(HTML),--html ../$(HTML))

redteam:              ## Red teaming promptfoo contre un backend déployé
	npx promptfoo@latest redteam run -c security/promptfooconfig.yaml -o security/reports/promptfoo-$$(date +%Y%m%d).json

# --- Évaluation (module 12) ----------------------------------------------------------------------------
eval-add-from-trace:  ## Ajoute une session mal notée au jeu de régression : make eval-add-from-trace TRACE=<thread_id>
	$(PY) scripts/eval_tools.py add-from-trace --trace $(TRACE) $(if $(INPUT),--input "$(INPUT)") $(if $(EXPECT),--expect $(EXPECT))

eval-calibrate:       ## Accord entre le juge et les annotations humaines
	$(PY) scripts/eval_tools.py calibrate

# --- Observabilité et FinOps (module 13) ---------------------------------------------------------------
finops-bench:         ## Effet cumulé des leviers de coût sur 200 conversations
	$(PY) scripts/finops.py bench

finops-reconcile:     ## Coût calculé depuis les traces contre facture des clouds
	$(PY) scripts/finops.py reconcile

finops-spike:         ## Rafale de rapports analyste pour déclencher l'alerte de coût
	$(PY) scripts/finops.py spike --api $$($(PY) -c "import yaml;print(yaml.safe_load(open('config/backends.yaml'))['$(BACKEND)']['api_url'] or 'http://localhost:8080')")

load-test:            ## Test de charge k6 : make load-test API_URL=... [VUS=20]
	k6 run -e API_URL=$(API_URL) -e VUS=$${VUS:-20} load/shopassist.js

# --- Exploitation (module 15) --------------------------------------------------------------------------
canary:               ## make canary AGENT=refund CLOUD=aws VERSION=1.3.0 PERCENT=10
	$(OPS) canary --agent $(AGENT) --cloud $(CLOUD) --version $(VERSION) --percent $(PERCENT)

rollback:             ## make rollback AGENT=refund CLOUD=aws
	$(OPS) rollback --agent $(AGENT) --cloud $(CLOUD)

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

governance-report:    ## Registre consolidé des agents (propriétaire, évaluations, revues d'accès)
	$(PY) scripts/governance_report.py

manifests-check:      ## Vérifie les manifestes d'agents (empreinte du prompt, version de la carte)
	$(PY) scripts/check_manifests.py

# --- Déploiements applicatifs (pipeline app, module 14.2) ----------------------------------------------
STAGE ?= staging
deploy-aws:           ## Pousse les images et met à jour les runtimes AgentCore et l'API (TAG=..., STAGE=...)
	$(MAKE) aws-push-images aws-push-api TAG=$(TAG)
	cd infra/envs/aws && terraform init -backend-config=../../backend-aws.hcl -input=false >/dev/null && terraform apply -auto-approve -var image_tag=$(TAG) -target=module.agentcore -target=module.api

deploy-azure:         ## Hosted agents (azd deploy) et API Container Apps
	cd infra/azure-agents && azd deploy --environment $(STAGE)
	$(MAKE) azure-push-api TAG=$(TAG)
	az containerapp update -n api -g $(AZURE_RG) --image $$(az acr list -g $(AZURE_RG) --query [0].loginServer -o tsv)/shopassist-api:$(TAG) -o none

deploy-gcp:           ## Agents Agent Runtime (SDK) et API Cloud Run
	$(MAKE) gcp-deploy-agents
	gcloud run deploy shopassist-api --region $(GCP_REGION) --source . --quiet
