# Image officielle Python via le miroir ECR Public : pas de limite de téléchargement Docker Hub dans CodeBuild
FROM public.ecr.aws/docker/library/python:3.12-slim
# Correctifs de sécurité de l'image de base (le scan Trivy du pipeline bloque les vulnérabilités HIGH corrigées)
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY core/domain /src/core/domain
COPY mcp-servers/orders /src/mcp-servers/orders
COPY docs/knowledge /src/docs/knowledge
COPY agents/analyst /src/agents/analyst
RUN pip install --no-cache-dir  /src/core/domain  "/src/agents/analyst[observability]"
# Port d'écoute : 9004 par défaut (compose, AgentCore) ; 8088 pour les hosted agents Foundry (buildArgs d'azure.yaml)
ARG PORT=9004
ENV PORT=${PORT} KNOWLEDGE_DIR=/src/docs/knowledge
EXPOSE ${PORT}
WORKDIR /src/agents/analyst
# Module 5.4 : sur AgentCore, AGENT_OBSERVABILITY_ENABLED=true lance l'agent sous ADOT (traces vers CloudWatch).
CMD ["sh", "-c", "if [ \"$AGENT_OBSERVABILITY_ENABLED\" = true ]; then exec opentelemetry-instrument python -m analyst_agent.server; else exec python -m analyst_agent.server; fi"]
