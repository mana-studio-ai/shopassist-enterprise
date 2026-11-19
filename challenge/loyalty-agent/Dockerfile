# Image officielle Python via le miroir ECR Public : pas de limite de téléchargement Docker Hub dans CodeBuild
FROM public.ecr.aws/docker/library/python:3.12-slim
# Correctifs de sécurité de l'image de base (le scan Trivy du pipeline bloque les vulnérabilités HIGH corrigées)
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY core/domain /src/core/domain
COPY mcp-servers/orders /src/mcp-servers/orders
COPY docs/knowledge /src/docs/knowledge
COPY challenge/loyalty-agent /src/challenge/loyalty-agent
RUN pip install --no-cache-dir  /src/core/domain  /src/challenge/loyalty-agent
ENV PORT=9005 KNOWLEDGE_DIR=/src/docs/knowledge
EXPOSE 9005
WORKDIR /src/challenge/loyalty-agent
CMD ["python", "-m", "loyalty_agent.server"]
