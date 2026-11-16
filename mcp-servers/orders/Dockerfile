FROM python:3.12-slim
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
