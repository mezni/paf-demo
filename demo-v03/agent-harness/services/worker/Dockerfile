FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml /app/pyproject.toml
COPY packages/harness-core /app/packages/harness-core
COPY services/worker/app /app/app
RUN pip install --no-cache-dir pydantic httpx PyJWT redis aio-pika /app/packages/harness-core
CMD ["python", "-m", "app.main"]
