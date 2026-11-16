.PHONY: help install test test-mcp test-orders test-orchestrator up down
COMPONENTS = mcp-servers/orders agents/orders-strands agents/refund-maf agents/knowledge-adk agents/analyst core/orchestrator

help:                 ## Liste des commandes
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  %-22s %s\n", $$1, $$2}'
install:              ## Crée un environnement Python par composant (cf. docs/adr/0001)
	@for c in $(COMPONENTS); do echo "→ $$c"; (cd $$c && uv venv -q .venv && uv pip install -q --prerelease=allow --python .venv/bin/python -e ".[test]"); done
test: test-mcp test-orders test-refund test-knowledge test-analyst test-orchestrator  ## Lance tous les tests
test-mcp:             ## Serveur MCP Commandes
	cd mcp-servers/orders && .venv/bin/python -m pytest -q
test-orders:          ## Agent Commandes (Strands, A2A 0.3)
	cd agents/orders-strands && .venv/bin/python -m pytest -q
test-orchestrator:    ## Orchestrateur, de bout en bout (A2A 1.x → 0.3 → MCP)
	cd core/orchestrator && .venv/bin/python -m pytest -q
up:                   ## Lance tout le système en local
	docker compose up -d --build
down:                 ## Arrête le système local et supprime les volumes
	docker compose down -v
test-refund:          ## Agent Remboursement (Agent Framework, A2A 1.0)
	cd agents/refund-maf && .venv/bin/python -m pytest -q
test-knowledge:       ## Agent Connaissance (Google ADK, A2A 1.0)
	cd agents/knowledge-adk && .venv/bin/python -m pytest -q
test-analyst:         ## Agent Analyste (LangGraph + bac à sable, A2A 1.0)
	cd agents/analyst && .venv/bin/python -m pytest -q
