# Image officielle Python via le miroir ECR Public : pas de limite de téléchargement Docker Hub dans CodeBuild
FROM public.ecr.aws/docker/library/python:3.12-slim
# Correctifs de sécurité de l'image de base (le scan Trivy du pipeline bloque les vulnérabilités HIGH corrigées)
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
COPY core /src/core
COPY config /src/config
RUN pip install --no-cache-dir /src/core/domain "/src/core/orchestrator[observability]"
ENV PORT=8080
WORKDIR /src/core/orchestrator
EXPOSE 8080
# Module 5.4 : sur AgentCore, AGENT_OBSERVABILITY_ENABLED=true lance le serveur sous ADOT (traces vers CloudWatch).
CMD ["sh", "-c", "if [ \"$AGENT_OBSERVABILITY_ENABLED\" = true ]; then exec opentelemetry-instrument python -m shopassist_orchestrator.server; else exec python -m shopassist_orchestrator.server; fi"]
