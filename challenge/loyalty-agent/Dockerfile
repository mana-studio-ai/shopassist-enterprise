# Image officielle Python via le miroir ECR Public : pas de limite de téléchargement Docker Hub dans CodeBuild
FROM public.ecr.aws/docker/library/python:3.12-slim
# Correctifs de sécurité de l'image de base (le scan Trivy du pipeline bloque les vulnérabilités HIGH corrigées)
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY core/domain /src/core/domain
COPY challenge/loyalty-agent /src/challenge/loyalty-agent
RUN pip install --no-cache-dir  /src/core/domain  "/src/challenge/loyalty-agent[observability]"
# LOYALTY_MODE=mcp : même image, serveur des outils get_points et grant_gesture (port 8105)
ENV PORT=9005
EXPOSE 9005 8105
WORKDIR /src/challenge/loyalty-agent
# Sur AgentCore, AGENT_OBSERVABILITY_ENABLED=true lance l'agent sous ADOT (traces vers CloudWatch, module 5.4)
CMD ["sh", "-c", "if [ \"$AGENT_OBSERVABILITY_ENABLED\" = true ]; then exec opentelemetry-instrument python -m loyalty_agent.server; else exec python -m loyalty_agent.server; fi"]
