FROM python:3.12-slim
WORKDIR /app
COPY packages/harness-core /app/packages/harness-core
COPY services/agents/dev-agent/app /app/app
RUN pip install --no-cache-dir fastapi uvicorn pydantic /app/packages/harness-core
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]
