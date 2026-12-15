# Image officielle Python via le miroir ECR Public : pas de limite de téléchargement Docker Hub dans CodeBuild
# Azure (ACR Tasks) : --build-arg BASE_IMAGE=<registre>/base/python:3.12-slim (évite la limite de débit d'ECR Public)
ARG BASE_IMAGE=public.ecr.aws/docker/library/python:3.12-slim
FROM ${BASE_IMAGE}
# Correctifs de sécurité de l'image de base (le scan Trivy du pipeline bloque les vulnérabilités HIGH corrigées)
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY core/domain /src/core/domain
COPY mcp-servers/orders /src/mcp-servers/orders
COPY docs/knowledge /src/docs/knowledge
COPY mcp-servers/orders /src/mcp-servers/orders
RUN pip install --no-cache-dir  /src/core/domain  /src/mcp-servers/orders
ENV PORT=8100 KNOWLEDGE_DIR=/src/docs/knowledge
EXPOSE 8100
WORKDIR /src/mcp-servers/orders
CMD ["python", "-m", "orders_mcp.server"]
