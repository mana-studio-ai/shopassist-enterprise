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
| Terraform | `terraform` | ≥ 1.11 (verrou natif S3) |

> Note : MCP 2.x a renommé `FastMCP` en `MCPServer` (`from mcp.server.mcpserver import MCPServer`).
