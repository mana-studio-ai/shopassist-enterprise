FROM python:3.12-slim
WORKDIR /app
COPY core/domain /src/core/domain
COPY mcp-servers/orders /src/mcp-servers/orders
COPY docs/knowledge /src/docs/knowledge
COPY agents/refund-maf /src/agents/refund-maf
RUN pip install --no-cache-dir --pre /src/core/domain  /src/agents/refund-maf
ENV PORT=9003 KNOWLEDGE_DIR=/src/docs/knowledge
EXPOSE 9003
WORKDIR /src/agents/refund-maf
CMD ["python", "-m", "refund_agent.server"]
