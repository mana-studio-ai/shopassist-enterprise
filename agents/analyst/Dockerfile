FROM python:3.12-slim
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
