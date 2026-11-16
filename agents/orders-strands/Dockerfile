FROM python:3.12-slim
WORKDIR /app
COPY core/domain /src/core/domain
COPY mcp-servers/orders /src/mcp-servers/orders
COPY docs/knowledge /src/docs/knowledge
COPY agents/orders-strands /src/agents/orders-strands
RUN pip install --no-cache-dir  /src/core/domain  /src/agents/orders-strands
ENV PORT=9001 KNOWLEDGE_DIR=/src/docs/knowledge
EXPOSE 9001
WORKDIR /src/agents/orders-strands
CMD ["python", "-m", "orders_agent.server"]
