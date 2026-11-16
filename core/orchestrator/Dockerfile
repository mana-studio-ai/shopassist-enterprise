FROM python:3.12-slim
# Correctifs de sécurité de l'image de base (le scan Trivy du pipeline bloque les vulnérabilités HIGH corrigées)
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
COPY core /src/core
COPY config /src/config
RUN pip install --no-cache-dir /src/core/domain /src/core/orchestrator
ENV PORT=8080
WORKDIR /src/core/orchestrator
EXPOSE 8080
CMD ["python", "-m", "shopassist_orchestrator.server"]
