.PHONY: help install test test-mcp test-orders test-refund test-knowledge test-analyst test-orchestrator test-api up down dev dev-naive api-dev api-dev-naive scenarios eval console-build console-dev
COMPONENTS = mcp-servers/orders agents/orders-strands agents/refund-maf agents/knowledge-adk agents/analyst challenge/loyalty-agent core/orchestrator api

help:                 ## Liste des commandes
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  %-22s %s\n", $$1, $$2}'
install:              ## Crée un environnement Python par composant (cf. docs/adr/0001)
	@for c in $(COMPONENTS); do echo "→ $$c"; (cd $$c && uv venv -q .venv && uv pip install -q --prerelease=allow --python .venv/bin/python -e ".[test]"); done
test: test-mcp test-orders test-refund test-knowledge test-analyst test-loyalty test-orchestrator test-api  ## Lance tous les tests
# Les tests n'appellent jamais un cloud, même si le shell ou .env définit LLM_PROVIDER=bedrock (pile Docker).
test test-mcp test-orders test-refund test-knowledge test-analyst test-loyalty test-orchestrator test-api: export LLM_PROVIDER := fake
# Ni les ressources AWS branchées par .env (mémoire, Code Interpreter, garde-fou, passerelle, orchestrateur distant).
CLOUD_VARS = AGENTCORE_TARGET AGENTCORE_MEMORY_ID CODE_INTERPRETER_ID GUARDRAIL_ID GUARDRAIL_VERSION KNOWLEDGE_BACKEND TOOLS_GATEWAY_URL \
             TOOLS_GATEWAY_TARGET GATEWAY_CLIENT_SECRET_NAME ORCHESTRATOR_URL ORCHESTRATOR_TOKEN KEY_VAULT_URL
PYTEST = env $(foreach v,$(CLOUD_VARS),-u $(v)) .venv/bin/python -m pytest -q
test-mcp:             ## Serveur MCP Commandes
	cd mcp-servers/orders && $(PYTEST)
test-orders:          ## Agent Commandes (Strands, A2A 0.3)
	cd agents/orders-strands && $(PYTEST)
test-orchestrator:    ## Orchestrateur, de bout en bout (A2A 1.x → 0.3 → MCP)
	cd core/orchestrator && $(PYTEST)
up:                   ## Lance tout le système en local
	docker compose up -d --build
down:                 ## Arrête le système local et supprime les volumes
	docker compose down -v
test-refund:          ## Agent Remboursement (Agent Framework, A2A 1.0)
	cd agents/refund-maf && $(PYTEST)
test-knowledge:       ## Agent Connaissance (Google ADK, A2A 1.0)
	cd agents/knowledge-adk && $(PYTEST)
test-analyst:         ## Agent Analyste (LangGraph + bac à sable, A2A 1.0)
	cd agents/analyst && $(PYTEST)
test-loyalty:         ## Agent Fidélité et son serveur d'outils (défi final, module 18)
	cd challenge/loyalty-agent && $(PYTEST)
test-api:             ## API (chat, approbations, sécurité), sur la pile locale
	cd api && $(PYTEST)
BACKEND ?= local
REPEAT ?= 1
PY = api/.venv/bin/python
# Version naïve (module 1) : agent Commandes sur Nova 2 Lite (Bedrock), à côté de la pile stricte.
NAIVE_PORT_BASE ?= 9020
NAIVE_PROVIDER ?= bedrock
NAIVE_MODEL ?= eu.amazon.nova-2-lite-v1:0
AWS_PROFILE ?= formation
AWS_REGION ?= eu-central-1
dev:                  ## Pile locale sans Docker (ports 8100, 9001 à 9004 ; DEV_PORT_BASE=9010 pour les décaler)
	$(PY) scripts/devstack.py
dev-naive:            ## Version naïve sur Nova 2 Lite, sans contrôle d'identité (module 1) : ports 9120, 9021 à 9024
	DEV_PORT_BASE=$(NAIVE_PORT_BASE) LLM_PROVIDER_ORDERS=$(NAIVE_PROVIDER) BEDROCK_MODEL_MAIN=$(NAIVE_MODEL) \
	AWS_PROFILE=$(AWS_PROFILE) AWS_REGION=$(AWS_REGION) \
	$(PY) scripts/devstack.py --naive --catalog config/agents.naive.yaml
api-dev:              ## API locale sur le port 8080 (après make dev)
	cd api && AGENTS_CATALOG=../config/agents.dev.yaml BEDROCK_MODEL_FALLBACK=$${BEDROCK_MODEL_FALLBACK:-eu.amazon.nova-lite-v1:0} \
	  OTEL_METRIC_EXPORT_INTERVAL=$${OTEL_METRIC_EXPORT_INTERVAL:-10000} \
	  .venv/bin/uvicorn shopassist_api.main:app --port 8080
api-dev-naive:        ## API de la version naïve sur le port 8081 (après make dev-naive), coût non suivi
	cd api && AGENTS_CATALOG=../config/agents.naive.yaml COST_TRACKING=false .venv/bin/uvicorn shopassist_api.main:app --port 8081
scenarios:            ## Les 6 scénarios de recette : make scenarios BACKEND=aws
	cd scripts && ../$(PY) scenarios.py --backend $(BACKEND) --repeat $(REPEAT)
eval:                 ## Suite d'évaluation et portes de qualité : make eval BACKEND=aws
	cd scripts && ../$(PY) run_evals.py --backend $(BACKEND)
API_URL ?= http://localhost:8080
console-build:        ## Construit la Console : make console-build API_URL=https://... [BACKEND=aws]
	cd console && npm ci --silent && npm run build && printf '{ "backends": { "%s": "%s" } }\n' "$(BACKEND)" "$(API_URL)" > dist/config.json
console-dev:          ## Console en développement sur http://localhost:3000
	cd console && npm run dev

include cloud.mk
