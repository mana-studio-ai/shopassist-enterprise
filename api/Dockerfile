# Image officielle Python via le miroir ECR Public : pas de limite de téléchargement Docker Hub dans CodeBuild
# Azure (ACR Tasks) : --build-arg BASE_IMAGE=<registre>/base/python:3.12-slim (évite la limite de débit d'ECR Public)
ARG BASE_IMAGE=public.ecr.aws/docker/library/python:3.12-slim
FROM ${BASE_IMAGE}
# Correctifs de sécurité de l'image de base (le scan Trivy du pipeline bloque les vulnérabilités HIGH corrigées)
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
COPY core /src/core
COPY config /src/config
COPY security /src/security
COPY evals /src/evals
COPY api /src/api
RUN pip install --no-cache-dir /src/core/domain /src/core/orchestrator /src/api
ENV AGENTS_CATALOG=/src/config/agents.docker.yaml PRICES_FILE=/src/config/prices.yaml \
    SHOPASSIST_ROOT=/src REPORTS_DIR=/src/evals/reports PORT=8080
WORKDIR /src/api
EXPOSE 8080
CMD ["sh", "-c", "uvicorn shopassist_api.main:app --host 0.0.0.0 --port ${PORT}"]
