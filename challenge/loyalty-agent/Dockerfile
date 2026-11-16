FROM python:3.12-slim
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
