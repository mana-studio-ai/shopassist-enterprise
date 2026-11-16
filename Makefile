.PHONY: help test test-mcp up down
help:            ## Liste des commandes
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  %-22s %s\n", $$1, $$2}'
test: test-mcp   ## Lance tous les tests
test-mcp:        ## Tests du serveur MCP Commandes
	cd mcp-servers/orders && uv run --extra test pytest -q
up:              ## Lance tout le système en local
	docker compose up -d --build
down:            ## Arrête le système local et supprime les volumes
	docker compose down -v
