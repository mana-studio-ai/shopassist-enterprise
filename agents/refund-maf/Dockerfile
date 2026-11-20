# Image officielle Python via le miroir ECR Public : pas de limite de téléchargement Docker Hub dans CodeBuild
FROM public.ecr.aws/docker/library/python:3.12-slim
# Correctifs de sécurité de l'image de base (le scan Trivy du pipeline bloque les vulnérabilités HIGH corrigées)
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY core/domain /src/core/domain
COPY mcp-servers/orders /src/mcp-servers/orders
COPY docs/knowledge /src/docs/knowledge
COPY agents/refund-maf /src/agents/refund-maf
ARG EXTRAS=observability
RUN pip install --no-cache-dir --pre /src/core/domain /src/mcp-servers/orders "/src/agents/refund-maf[${EXTRAS}]"
# Port d'écoute : 9003 par défaut (compose, AgentCore) ; 8088 pour les hosted agents Foundry (buildArgs d'azure.yaml)
ARG PORT=9003
ENV PORT=${PORT} KNOWLEDGE_DIR=/src/docs/knowledge
EXPOSE ${PORT}
WORKDIR /src/agents/refund-maf
# Module 5.4 : sur AgentCore, AGENT_OBSERVABILITY_ENABLED=true lance l'agent sous ADOT (traces vers CloudWatch).
CMD ["sh", "-c", "if [ \"$AGENT_OBSERVABILITY_ENABLED\" = true ]; then exec opentelemetry-instrument python -m refund_agent.server; else exec python -m refund_agent.server; fi"]
