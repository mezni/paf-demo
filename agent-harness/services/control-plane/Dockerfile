FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml /app/pyproject.toml
COPY packages/harness-core /app/packages/harness-core
COPY services/control-plane/app /app/app
RUN pip install --no-cache-dir fastapi uvicorn pydantic httpx PyJWT psycopg[binary] redis aio-pika /app/packages/harness-core
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
