# Image officielle Python via le miroir ECR Public : pas de limite de téléchargement Docker Hub dans CodeBuild
FROM public.ecr.aws/docker/library/python:3.12-slim
# Correctifs de sécurité de l'image de base (le scan Trivy du pipeline bloque les vulnérabilités HIGH corrigées)
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY core/domain /src/core/domain
COPY mcp-servers/orders /src/mcp-servers/orders
COPY docs/knowledge /src/docs/knowledge
COPY agents/knowledge-adk /src/agents/knowledge-adk
RUN pip install --no-cache-dir  /src/core/domain  "/src/agents/knowledge-adk[observability]"
ENV PORT=9002 KNOWLEDGE_DIR=/src/docs/knowledge
EXPOSE 9002
WORKDIR /src/agents/knowledge-adk
# Module 5.4 : sur AgentCore, AGENT_OBSERVABILITY_ENABLED=true lance l'agent sous ADOT (traces vers CloudWatch).
CMD ["sh", "-c", "if [ \"$AGENT_OBSERVABILITY_ENABLED\" = true ]; then exec opentelemetry-instrument python -m knowledge_agent.server; else exec python -m knowledge_agent.server; fi"]
