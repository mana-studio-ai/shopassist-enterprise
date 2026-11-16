FROM python:3.12-slim
COPY core /src/core
COPY config /src/config
COPY security /src/security
COPY evals /src/evals
COPY api /src/api
RUN pip install --no-cache-dir /src/core/domain /src/core/orchestrator /src/api
ENV AGENTS_CATALOG=/src/config/agents.docker.yaml PORT=8080
WORKDIR /src/api
EXPOSE 8080
CMD ["sh", "-c", "uvicorn shopassist_api.main:app --host 0.0.0.0 --port ${PORT}"]
