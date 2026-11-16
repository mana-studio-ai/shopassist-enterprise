FROM python:3.12-slim
# Correctifs de sécurité de l'image de base (le scan Trivy du pipeline bloque les vulnérabilités HIGH corrigées)
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY core/domain /src/core/domain
COPY mcp-servers/orders /src/mcp-servers/orders
COPY docs/knowledge /src/docs/knowledge
COPY agents/analyst /src/agents/analyst
RUN pip install --no-cache-dir  /src/core/domain  /src/agents/analyst
ENV PORT=9004 KNOWLEDGE_DIR=/src/docs/knowledge
EXPOSE 9004
WORKDIR /src/agents/analyst
CMD ["python", "-m", "analyst_agent.server"]
