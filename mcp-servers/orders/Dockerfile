FROM python:3.12-slim
WORKDIR /app
COPY core/domain /core/domain
COPY mcp-servers/orders /app
RUN pip install --no-cache-dir /core/domain . 
ENV PORT=8100
EXPOSE 8100
CMD ["python", "-m", "orders_mcp.server"]
