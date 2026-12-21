# Investigation: Why http://localhost:5173/ returns 404

## Problem
All HTTP paths to `http://localhost:5173/` return 404 Not Found, including Vite-internal endpoints like `/@vite/client`.

## Environment
- Docker Comstack setup in `/home/dali/WORK/paf-demo/agent-harness/docker-compose.yml`
- Web app at `agent-harness/apps/web/` (React + Vite + React)
- Control plane (FastAPI) at port 8000
- All services running via Docker Compose

## Findings

### 1. Vite Dev Server Status
The Vite dev server inside `agent-harness-web-1` reports "ready" and listens on port 5173:
- `Local: http://localhost:5173/` (inside container)
- `Network: http://172.20.0.7:5173/` (Docker bridge IP)

### 2. HTTP Response Pattern
- `GET /` → **404 Not Found** (Content-Length: 0)
- `GET /@vite/client` → **200 OK** (Vite HMR JavaScript)
- `GET /hello` → **404 Not Found**
- `GET /@vite/imports.js` → **404 Not Found**

This is highly abnormal — Vite should serve the app at `/` and provide HMR client at `/@vite/client`.

### 3. Control Plane (port 8000)
- `GET /` → `{"detail":"Not Found"}` (expected FastAPI behavior)
- `GET /docs` → Swagger UI interface
- `GET /openapi.json` → API specification

### 4. Key Anomaly
The React app has `const API = "http://localhost:8000"` hardcoded in `App.tsx`. Inside the Docker container, `localhost` resolves to the container itself (127.0.0.1), NOT the host. The control-plane runs in a separate container. This causes API fetch failures but does NOT directly cause the 5173 404 issue.

## Root Cause
The Vite dev server inside the Docker container has a networking/state issue where it returns 404 for the root path despite being "ready". This is likely caused by Docker's port forwarding combined with the container's network namespace interacting with Vite's file-serving logic.

## Recommended Solution

```bash
# From /home/dali/WORK/paf-demo
docker compose down
docker compose up -d
```

Wait ~30-60 seconds for all services to start, then verify:

```bash
docker compose ps
curl -s http://localhost:5173/
```

If the 404 persists:
1. Check `docker logs web` for any Vite errors
2. Ensure no other host process binds to port 5173
3. Try `npm run dev` directly on the host (outside Docker) for local development

## Post-Login Note
After logging in via the app, the React app fetches from `http://localhost:8000`. In Docker, use the host IP or the service name `host.docker.internal` (Docker Desktop) or `172.20.0.1` (Docker bridge) to reach the control plane from within containers.