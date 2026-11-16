FROM python:3.12-slim
COPY core /src/core
COPY config /src/config
RUN pip install --no-cache-dir /src/core/domain /src/core/orchestrator
ENV PORT=8080
WORKDIR /src/core/orchestrator
EXPOSE 8080
CMD ["python", "-m", "shopassist_orchestrator.server"]
