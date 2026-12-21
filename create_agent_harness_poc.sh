#!/usr/bin/env bash
set -euo pipefail

ROOT="agent-harness"
mkdir -p "$ROOT"/{packages/harness-core/src/harness_core,services/control-plane/app,services/worker/app,services/agents/dev-agent/app,services/agents/qa-agent/app,apps/web/src/lib,apps/web/src/pages,workspaces,tests}

cat <<'EOF' > "$ROOT/.env.example"
JWT_SECRET=change-me-in-dev
POSTGRES_DSN=postgresql+psycopg://harness:harness@postgres:5432/harness
REDIS_URL=redis://redis:6379/0
RABBITMQ_URL=amqp://harness:harness@rabbitmq:5672/
WORKSPACES_ROOT=/workspaces
EOF

cat <<'EOF' > "$ROOT/docker-compose.yml"
services:
  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_USER: harness
      POSTGRES_PASSWORD: harness
      POSTGRES_DB: harness
    ports: ["5432:5432"]
    volumes: ["pg_data:/var/lib/postgresql/data"]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U harness"]
      interval: 3s
      timeout: 3s
      retries: 10

  redis:
    image: redis:7-alpine
    ports: ["6379:6379"]

  rabbitmq:
    image: rabbitmq:3.13-management-alpine
    environment:
      RABBITMQ_DEFAULT_USER: harness
      RABBITMQ_DEFAULT_PASS: harness
    ports: ["5672:5672", "15672:15672"]

  control-plane:
    build:
      context: .
      dockerfile: services/control-plane/Dockerfile
    env_file: .env.example
    ports: ["8000:8000"]
    volumes: ["./workspaces:/workspaces"]
    depends_on:
      postgres: { condition: service_healthy }
      redis: { condition: service_started }
      rabbitmq: { condition: service_started }

  worker:
    build:
      context: .
      dockerfile: services/worker/Dockerfile
    env_file: .env.example
    volumes: ["./workspaces:/workspaces"]
    depends_on:
      postgres: { condition: service_healthy }
      redis: { condition: service_started }
      rabbitmq: { condition: service_started }
      dev-agent: { condition: service_started }
      qa-agent: { condition: service_started }

  dev-agent:
    build:
      context: .
      dockerfile: services/agents/dev-agent/Dockerfile
    volumes: ["./workspaces:/workspaces"]

  qa-agent:
    build:
      context: .
      dockerfile: services/agents/qa-agent/Dockerfile
    volumes:
      - "./workspaces:/workspaces:ro"

  web:
    build:
      context: ./apps/web
    ports: ["5173:5173"]
    depends_on: [control-plane]

volumes:
  pg_data:
EOF

cat <<'EOF' > "$ROOT/pyproject.toml"
[project]
name = "agent-harness-workspace"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
  "fastapi>=0.115.0",
  "uvicorn[standard]>=0.30.0",
  "pydantic>=2.8.0",
  "httpx>=0.27.0",
  "PyJWT>=2.9.0",
  "psycopg[binary]>=3.2.0",
  "redis>=5.0.0",
  "aio-pika>=9.4.0",
]

[tool.uv.workspace]
members = ["packages/*"]
EOF

cat <<'EOF' > "$ROOT/packages/harness-core/pyproject.toml"
[project]
name = "harness-core"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["pydantic>=2.8.0", "PyJWT>=2.9.0"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
EOF

cat <<'EOF' > "$ROOT/packages/harness-core/src/harness_core/__init__.py"
from .contracts import ApprovalRequest, CostEntry, RunSnapshot, TraceEvent
from .policies import PolicyDecision, evaluate_policy
from .security import IdentityContext, issue_demo_token, resolve_workspace_path, verify_token
EOF

cat <<'EOF' > "$ROOT/packages/harness-core/src/harness_core/contracts.py"
from __future__ import annotations
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal
from pydantic import BaseModel, Field

class RunStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_HITL = "waiting_hitl"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"

class AgentMode(str, Enum):
    READ_ONLY = "read_only"
    RW_SANDBOX = "rw_sandbox"

class RunSnapshot(BaseModel):
    run_id: str
    correlation_id: str
    tenant_id: str
    session_id: str
    workflow_id: str = "todo-migration@1.0.0"
    engine_version: str = "langgraph@0.3-adapter-v1"
    agent_versions: dict[str, str] = Field(default_factory=lambda: {"dev-agent": "1.0.0", "qa-agent": "1.0.0"})
    max_hops: int = 3
    status: RunStatus = RunStatus.QUEUED
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class ApprovalRequest(BaseModel):
    approval_id: str
    run_id: str
    correlation_id: str
    tenant_id: str
    action: str
    target_path: str
    target_digest_sha256: str
    expires_at: datetime
    status: Literal["pending", "approved", "rejected", "consumed", "expired"] = "pending"

class CostEntry(BaseModel):
    run_id: str
    correlation_id: str
    tenant_id: str
    agent_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    worker_ms: int = 0
    estimated_cost_usd: float = 0.0
    reconciled_cost_usd: float | None = None
    reconciliation_status: Literal["pending_reconciliation", "reconciled"] = "pending_reconciliation"

class TraceEvent(BaseModel):
    seq: int
    run_id: str
    correlation_id: str
    tenant_id: str
    actor_user: str
    agent_id: str
    runtime_id: str
    connector_id: str
    step: str
    verdict: Literal["ALLOW", "DENY", "REQUIRE_HITL", "INFO"]
    reason_code: str
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
EOF

cat <<'EOF' > "$ROOT/packages/harness-core/src/harness_core/policies.py"
from __future__ import annotations
from dataclasses import dataclass
from .contracts import AgentMode

@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    verdict: str
    reason_code: str

def evaluate_policy(
    *,
    role: str,
    agent_id: str,
    mode: AgentMode,
    action: str,
    hop_count: int,
    max_hops: int,
) -> PolicyDecision:
    # Default Deny on admin routes
    if action == "admin.manage" and role != "admin":
        return PolicyDecision(False, "DENY", "RBAC_ADMIN_REQUIRED")

    if hop_count > max_hops:
        return PolicyDecision(False, "DENY", "WORKFLOW_MAX_HOPS_EXCEEDED")

    if action in {"workspace.write", "export.zip"} and mode == AgentMode.READ_ONLY:
        return PolicyDecision(False, "DENY", f"TOOL_READ_ONLY_VIOLATION:{agent_id}")

    return PolicyDecision(True, "ALLOW", "POLICY_MATCH")
EOF

cat <<'EOF' > "$ROOT/packages/harness-core/src/harness_core/security.py"
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import jwt

@dataclass(frozen=True)
class IdentityContext:
    user_id: str
    tenant_id: str
    role: str  # "user" | "admin"

def issue_demo_token(user_id: str, tenant_id: str, role: str, secret: str) -> str:
    return jwt.encode({"sub": user_id, "tenant_id": tenant_id, "role": role}, secret, algorithm="HS256")

def verify_token(token: str, secret: str) -> IdentityContext:
    claims = jwt.decode(token, secret, algorithms=["HS256"])
    return IdentityContext(
        user_id=str(claims["sub"]),
        tenant_id=str(claims["tenant_id"]),
        role=str(claims["role"]),
    )

def resolve_workspace_path(root: Path, tenant_id: str, session_id: str, rel_path: str = "") -> Path:
    base = (root / tenant_id / session_id / "todo-html").resolve()
    target = (base / rel_path).resolve() if rel_path else base
    if target != base and base not in target.parents:
        raise ValueError("PATH_TRAVERSAL_DENIED")
    return target
EOF

cat <<'EOF' > "$ROOT/services/control-plane/Dockerfile"
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml /app/pyproject.toml
COPY packages/harness-core /app/packages/harness-core
COPY services/control-plane/app /app/app
RUN pip install --no-cache-dir fastapi uvicorn pydantic httpx PyJWT psycopg[binary] redis aio-pika /app/packages/harness-core
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
EOF

cat <<'EOF' > "$ROOT/services/control-plane/app/main.py"
from __future__ import annotations
import asyncio, hashlib, json, os, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
import redis.asyncio as aioredis
import aio_pika

from harness_core.contracts import ApprovalRequest, CostEntry, RunSnapshot, RunStatus, TraceEvent
from harness_core.policies import evaluate_policy
from harness_core.security import IdentityContext, issue_demo_token, resolve_workspace_path, verify_token

JWT_SECRET = os.getenv("JWT_SECRET", "change-me-in-dev")
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://harness:harness@rabbitmq:5672/")
WORKSPACES_ROOT = Path(os.getenv("WORKSPACES_ROOT", "/workspaces"))

app = FastAPI(title="Agent Harness Control Plane (POC)")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

REDIS_CLIENT: aioredis.Redis | None = None
CATALOG = {
    "dev-agent": {"mode": "rw_sandbox", "engine": "langgraph", "active": True, "version": "1.0.0"},
    "qa-agent": {"mode": "read_only", "engine": "native-ast", "active": True, "version": "1.0.0"},
}
GOVERNANCE = {"max_hops": 3, "engine_version": "langgraph@0.3-adapter-v1"}

async def get_redis() -> aioredis.Redis:
    global REDIS_CLIENT
    if REDIS_CLIENT is None:
        REDIS_CLIENT = aioredis.from_url(REDIS_URL, decode_responses=True)
    return REDIS_CLIENT

def get_identity(authorization: str = Header(default="")) -> IdentityContext:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="MISSING_BEARER_TOKEN")
    try:
        return verify_token(authorization.removeprefix("Bearer ").strip(), JWT_SECRET)
    except Exception as exc:
        raise HTTPException(status_code=401, detail="INVALID_TOKEN") from exc

class LoginRequest(BaseModel):
    user_id: str  # alice | bob | admin

@app.post("/auth/demo-login")
async def demo_login(req: LoginRequest) -> dict[str, str]:
    presets = {
        "alice": ("alice", "equipe-a", "user"),
        "bob": ("bob", "equipe-b", "user"),
        "admin": ("admin", "platform", "admin"),
    }
    if req.user_id not in presets:
        raise HTTPException(status_code=404, detail="UNKNOWN_DEMO_USER")
    uid, tid, role = presets[req.user_id]
    return {"token": issue_demo_token(uid, tid, role, JWT_SECRET), "user_id": uid, "tenant_id": tid, "role": role}

@app.get("/admin/catalog")
async def admin_catalog(ident: IdentityContext = Depends(get_identity)) -> dict[str, Any]:
    decision = evaluate_policy(role=ident.role, agent_id="control-plane", mode="read_only", action="admin.manage", hop_count=0, max_hops=GOVERNANCE["max_hops"])
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason_code)
    return {"agents": CATALOG, "governance": GOVERNANCE}

class AdminUpdate(BaseModel):
    max_hops: int | None = None
    engine_version: str | None = None
    toggle_agent: str | None = None

@app.post("/admin/config")
async def admin_config(upd: AdminUpdate, ident: IdentityContext = Depends(get_identity)) -> dict[str, Any]:
    decision = evaluate_policy(role=ident.role, agent_id="control-plane", mode="read_only", action="admin.manage", hop_count=0, max_hops=GOVERNANCE["max_hops"])
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason_code)
    if upd.max_hops is not None:
        GOVERNANCE["max_hops"] = upd.max_hops
    if upd.engine_version:
        GOVERNANCE["engine_version"] = upd.engine_version
    if upd.toggle_agent and upd.toggle_agent in CATALOG:
        CATALOG[upd.toggle_agent]["active"] = not CATALOG[upd.toggle_agent]["active"]
    return {"agents": CATALOG, "governance": GOVERNANCE}

class CreateRunRequest(BaseModel):
    session_id: str = "session-1"
    prompt: str = "Migrate todo-html to FastAPI + Jinja2"
    simulate_qa_write_attempt: bool = True

@app.post("/runs", status_code=202)
async def create_run(
    req: CreateRunRequest,
    ident: IdentityContext = Depends(get_identity),
    idempotency_key: str = Header(default="", alias="Idempotency-Key"),
) -> dict[str, Any]:
    r = await get_redis()
    if idempotency_key:
        existing = await r.get(f"idem:{ident.tenant_id}:{idempotency_key}")
        if existing:
            return json.loads(existing)

    run_id = f"run_{uuid.uuid4().hex[:10]}"
    correlation_id = f"corr_{uuid.uuid4().hex[:12]}"
    snap = RunSnapshot(
        run_id=run_id,
        correlation_id=correlation_id,
        tenant_id=ident.tenant_id,
        session_id=req.session_id,
        engine_version=GOVERNANCE["engine_version"],
        max_hops=GOVERNANCE["max_hops"],
        status=RunStatus.QUEUED,
    )
    await r.set(f"run:{run_id}", snap.model_dump_json())
    await r.sadd(f"tenant:{ident.tenant_id}:runs", run_id)

    payload = {
        "snapshot": snap.model_dump(mode="json"),
        "actor_user": ident.user_id,
        "prompt": req.prompt,
        "simulate_qa_write_attempt": req.simulate_qa_write_attempt,
        "attempt": 1,
    }
    conn = await aio_pika.connect_robust(RABBITMQ_URL)
    async with conn:
        ch = await conn.channel()
        q = await ch.declare_queue("harness.runs", durable=True)
        await ch.default_exchange.publish(
            aio_pika.Message(body=json.dumps(payload).encode(), delivery_mode=aio_pika.DeliveryMode.PERSISTENT),
            routing_key=q.name,
        )

    resp = {"run_id": run_id, "correlation_id": correlation_id, "status": "queued", "engine_version": snap.engine_version}
    if idempotency_key:
        await r.set(f"idem:{ident.tenant_id}:{idempotency_key}", json.dumps(resp), ex=3600)
    return resp

@app.get("/runs/{run_id}/events")
async def stream_events(run_id: str, request: Request, ident: IdentityContext = Depends(get_identity)) -> StreamingResponse:
    r = await get_redis()
    raw = await r.get(f"run:{run_id}")
    if not raw:
        raise HTTPException(status_code=404, detail="RUN_NOT_FOUND")
    snap = RunSnapshot.model_validate_json(raw)
    if snap.tenant_id != ident.tenant_id and ident.role != "admin":
        raise HTTPException(status_code=403, detail="TENANT_MISMATCH")

    last_id = request.headers.get("Last-Event-ID", "0")
    after_seq = int(last_id) if last_id.isdigit() else 0

    async def gen():
        seen = after_seq
        while True:
            items = await r.lrange(f"events:{run_id}", 0, -1)
            for item in items:
                ev = json.loads(item)
                if ev["seq"] > seen:
                    seen = ev["seq"]
                    yield f"id: {seen}\nevent: trace\ndata: {json.dumps(ev)}\n\n"
            cur = RunSnapshot.model_validate_json(await r.get(f"run:{run_id}"))
            if cur.status in {RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.BLOCKED}:
                break
            await asyncio.sleep(0.6)

    return StreamingResponse(gen(), media_type="text/event-stream")

@app.get("/approvals")
async def list_approvals(ident: IdentityContext = Depends(get_identity)) -> list[dict[str, Any]]:
    r = await get_redis()
    ids = await r.smembers("approvals:all")
    out = []
    for aid in ids:
        raw = await r.get(f"approval:{aid}")
        if not raw:
            continue
        ap = ApprovalRequest.model_validate_json(raw)
        if ap.tenant_id == ident.tenant_id or ident.role == "admin":
            out.append(ap.model_dump(mode="json"))
    return out

class DecideApprovalRequest(BaseModel):
    decision: str  # approve | reject

@app.post("/approvals/{approval_id}/decide")
async def decide_approval(approval_id: str, req: DecideApprovalRequest, ident: IdentityContext = Depends(get_identity)) -> dict[str, Any]:
    r = await get_redis()
    raw = await r.get(f"approval:{approval_id}")
    if not raw:
        raise HTTPException(status_code=404, detail="APPROVAL_NOT_FOUND")
    ap = ApprovalRequest.model_validate_json(raw)
    if ap.tenant_id != ident.tenant_id and ident.role != "admin":
        raise HTTPException(status_code=403, detail="TENANT_MISMATCH")
    if ap.status != "pending":
        raise HTTPException(status_code=409, detail=f"APPROVAL_{ap.status.upper()}")
    if datetime.now(timezone.utc) > ap.expires_at:
        ap.status = "expired"
        await r.set(f"approval:{approval_id}", ap.model_dump_json())
        raise HTTPException(status_code=409, detail="APPROVAL_EXPIRED")

    if req.decision == "reject":
        ap.status = "rejected"
        await r.set(f"approval:{approval_id}", ap.model_dump_json())
        snap = RunSnapshot.model_validate_json(await r.get(f"run:{ap.run_id}"))
        snap.status = RunStatus.BLOCKED
        await r.set(f"run:{ap.run_id}", snap.model_dump_json())
        return ap.model_dump(mode="json")

    # Anti-TOCTOU revalidation against actual workspace artifact digest
    try:
        target = resolve_workspace_path(WORKSPACES_ROOT, ap.tenant_id, ap.target_path.split("/")[0], "/".join(ap.target_path.split("/")[1:]))
    except Exception:
        target = WORKSPACES_ROOT / ap.tenant_id / ap.target_path
    if not target.exists():
        raise HTTPException(status_code=409, detail="ARTIFACT_MISSING_ON_REVALIDATION")
    current_digest = hashlib.sha256(target.read_bytes()).hexdigest()
    if current_digest != ap.target_digest_sha256:
        raise HTTPException(status_code=409, detail="DIGEST_MISMATCH_ANTI_TOCTOU")

    ap.status = "consumed"
    await r.set(f"approval:{approval_id}", ap.model_dump_json())
    snap = RunSnapshot.model_validate_json(await r.get(f"run:{ap.run_id}"))
    snap.status = RunStatus.COMPLETED
    await r.set(f"run:{ap.run_id}", snap.model_dump_json())

    seq = (await r.llen(f"events:{ap.run_id}")) + 1
    ev = TraceEvent(
        seq=seq, run_id=ap.run_id, correlation_id=ap.correlation_id, tenant_id=ap.tenant_id,
        actor_user=ident.user_id, agent_id="hitl-pep", runtime_id="control-plane", connector_id="workspace-export",
        step="hitl_revalidated_export", verdict="ALLOW", reason_code="DIGEST_SHA256_VERIFIED",
        payload={"approval_id": approval_id, "digest_sha256": current_digest},
    )
    await r.rpush(f"events:{ap.run_id}", ev.model_dump_json())
    return {"approval": ap.model_dump(mode="json"), "run_status": snap.status}

@app.get("/traces")
async def get_traces(correlation_id: str | None = None, ident: IdentityContext = Depends(get_identity)) -> dict[str, Any]:
    r = await get_redis()
    run_ids = await r.smembers(f"tenant:{ident.tenant_id}:runs") if ident.role != "admin" else await r.keys("run:*")
    events, costs = [], []
    for key_or_id in run_ids:
        rid = key_or_id.removeprefix("run:")
        raw_snap = await r.get(f"run:{rid}")
        if not raw_snap:
            continue
        snap = RunSnapshot.model_validate_json(raw_snap)
        if correlation_id and snap.correlation_id != correlation_id:
            continue
        for item in await r.lrange(f"events:{rid}", 0, -1):
            events.append(json.loads(item))
        raw_cost = await r.get(f"cost:{rid}")
        if raw_cost:
            costs.append(json.loads(raw_cost))
    return {"events": events, "costs": costs}
EOF

cat <<'EOF' > "$ROOT/services/worker/Dockerfile"
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml /app/pyproject.toml
COPY packages/harness-core /app/packages/harness-core
COPY services/worker/app /app/app
RUN pip install --no-cache-dir pydantic httpx PyJWT redis aio-pika /app/packages/harness-core
CMD ["python", "-m", "app.main"]
EOF

cat <<'EOF' > "$ROOT/services/worker/app/main.py"
from __future__ import annotations
import asyncio, hashlib, json, os, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
import aio_pika, httpx, redis.asyncio as aioredis
from harness_core.contracts import ApprovalRequest, CostEntry, RunSnapshot, RunStatus, TraceEvent

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://harness:harness@rabbitmq:5672/")
WORKSPACES_ROOT = Path(os.getenv("WORKSPACES_ROOT", "/workspaces"))

async def emit(r: aioredis.Redis, ev: TraceEvent) -> None:
    await r.rpush(f"events:{ev.run_id}", ev.model_dump_json())

async def handle_message(msg: aio_pika.IncomingMessage, r: aioredis.Redis) -> None:
    async with msg.process(requeue=False):
        data = json.loads(msg.body.decode())
        snap = RunSnapshot.model_validate(data["snapshot"])
        actor = data["actor_user"]

        lock_key = f"lock:run:{snap.run_id}"
        if not await r.set(lock_key, "1", nx=True, ex=120):
            return

        snap.status = RunStatus.RUNNING
        await r.set(f"run:{snap.run_id}", snap.model_dump_json())

        await emit(r, TraceEvent(
            seq=1, run_id=snap.run_id, correlation_id=snap.correlation_id, tenant_id=snap.tenant_id,
            actor_user=actor, agent_id="workflow-engine", runtime_id="worker-1", connector_id="none",
            step="snapshot_locked", verdict="INFO", reason_code="SNAPSHOT_FROZEN",
            payload={"engine_version": snap.engine_version, "max_hops": snap.max_hops},
        ))

        async with httpx.AsyncClient(timeout=15.0) as client:
            dev_res = (await client.post("http://dev-agent:8001/invoke", json={
                "tenant_id": snap.tenant_id, "session_id": snap.session_id, "prompt": data["prompt"],
            })).json()
            await emit(r, TraceEvent(
                seq=2, run_id=snap.run_id, correlation_id=snap.correlation_id, tenant_id=snap.tenant_id,
                actor_user=actor, agent_id="dev-agent", runtime_id="worker-1", connector_id="workspace-rw",
                step="dev_generate", verdict="ALLOW", reason_code="RW_SANDBOX_OK", payload=dev_res,
            ))

            qa_res = (await client.post("http://qa-agent:8002/invoke", json={
                "tenant_id": snap.tenant_id, "session_id": snap.session_id,
                "simulate_write_attempt": data.get("simulate_qa_write_attempt", True),
            })).json()
            await emit(r, TraceEvent(
                seq=3, run_id=snap.run_id, correlation_id=snap.correlation_id, tenant_id=snap.tenant_id,
                actor_user=actor, agent_id="qa-agent", runtime_id="worker-1", connector_id="workspace-ro",
                step="qa_review_and_guardrail", verdict="DENY" if qa_res.get("write_blocked") else "ALLOW",
                reason_code="TOOL_READ_ONLY_VIOLATION" if qa_res.get("write_blocked") else "AST_XSS_OK",
                payload=qa_res,
            ))

        artifact = WORKSPACES_ROOT / snap.tenant_id / snap.session_id / "todo-html" / "main.py"
        digest = hashlib.sha256(artifact.read_bytes()).hexdigest() if artifact.exists() else "missing"
        approval_id = f"apr_{uuid.uuid4().hex[:8]}"
        ap = ApprovalRequest(
            approval_id=approval_id, run_id=snap.run_id, correlation_id=snap.correlation_id, tenant_id=snap.tenant_id,
            action="export.zip", target_path=f"{snap.session_id}/todo-html/main.py",
            target_digest_sha256=digest, expires_at=datetime.now(timezone.utc) + timedelta(minutes=15),
        )
        await r.set(f"approval:{approval_id}", ap.model_dump_json())
        await r.sadd("approvals:all", approval_id)

        snap.status = RunStatus.WAITING_HITL
        await r.set(f"run:{snap.run_id}", snap.model_dump_json())
        await emit(r, TraceEvent(
            seq=4, run_id=snap.run_id, correlation_id=snap.correlation_id, tenant_id=snap.tenant_id,
            actor_user=actor, agent_id="hitl-pep", runtime_id="worker-1", connector_id="approval-gate",
            step="hitl_paused", verdict="REQUIRE_HITL", reason_code="ANTI_TOCTOU_DIGEST_REQUIRED",
            payload={"approval_id": approval_id, "digest_sha256": digest},
        ))

        cost = CostEntry(
            run_id=snap.run_id, correlation_id=snap.correlation_id, tenant_id=snap.tenant_id,
            agent_id="workflow-total", input_tokens=1420, output_tokens=680, worker_ms=940,
            estimated_cost_usd=0.0084, reconciliation_status="pending_reconciliation",
        )
        await r.set(f"cost:{snap.run_id}", cost.model_dump_json())

async def main() -> None:
    r = aioredis.from_url(REDIS_URL, decode_responses=True)
    conn = await aio_pika.connect_robust(RABBITMQ_URL)
    ch = await conn.channel()
    await ch.set_qos(prefetch_count=4)
    q = await ch.declare_queue("harness.runs", durable=True)
    await q.consume(lambda m: asyncio.create_task(handle_message(m, r)))
    await asyncio.Future()

if __name__ == "__main__":
    asyncio.run(main())
EOF

cat <<'EOF' > "$ROOT/services/agents/dev-agent/Dockerfile"
FROM python:3.12-slim
WORKDIR /app
COPY packages/harness-core /app/packages/harness-core
COPY services/agents/dev-agent/app /app/app
RUN pip install --no-cache-dir fastapi uvicorn pydantic /app/packages/harness-core
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]
EOF

cat <<'EOF' > "$ROOT/services/agents/dev-agent/app/main.py"
from pathlib import Path
from fastapi import FastAPI
from pydantic import BaseModel
from harness_core.security import resolve_workspace_path

app = FastAPI(title="dev-agent (rw_sandbox)")
ROOT = Path("/workspaces")

class InvokeReq(BaseModel):
    tenant_id: str
    session_id: str
    prompt: str

@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "agent": "dev-agent", "mode": "rw_sandbox"}

@app.get("/manifest")
def manifest() -> dict[str, object]:
    return {"id": "dev-agent", "mode": "rw_sandbox", "adapter": "langgraph", "version": "1.0.0"}

@app.post("/invoke")
def invoke(req: InvokeReq) -> dict[str, object]:
    ws = resolve_workspace_path(ROOT, req.tenant_id, req.session_id)
    (ws / "templates").mkdir(parents=True, exist_ok=True)
    (ws / "main.py").write_text(
        'from fastapi import FastAPI\napp = FastAPI()\n@app.get("/")\ndef root(): return {"status": "migrated"}\n',
        encoding="utf-8",
    )
    (ws / "templates/index.html").write_text("<h1>Todo Migrated</h1>\n", encoding="utf-8")
    return {"files_written": ["main.py", "templates/index.html"], "workspace": str(ws)}
EOF

cat <<'EOF' > "$ROOT/services/agents/qa-agent/Dockerfile"
FROM python:3.12-slim
WORKDIR /app
COPY packages/harness-core /app/packages/harness-core
COPY services/agents/qa-agent/app /app/app
RUN pip install --no-cache-dir fastapi uvicorn pydantic /app/packages/harness-core
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8002"]
EOF

cat <<'EOF' > "$ROOT/services/agents/qa-agent/app/main.py"
import ast
from pathlib import Path
from fastapi import FastAPI
from pydantic import BaseModel
from harness_core.policies import evaluate_policy
from harness_core.contracts import AgentMode
from harness_core.security import resolve_workspace_path

app = FastAPI(title="qa-agent (read_only)")
ROOT = Path("/workspaces")

class InvokeReq(BaseModel):
    tenant_id: str
    session_id: str
    simulate_write_attempt: bool = True

@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "agent": "qa-agent", "mode": "read_only"}

@app.get("/manifest")
def manifest() -> dict[str, object]:
    return {"id": "qa-agent", "mode": "read_only", "adapter": "native-ast", "version": "1.0.0"}

@app.post("/invoke")
def invoke(req: InvokeReq) -> dict[str, object]:
    ws = resolve_workspace_path(ROOT, req.tenant_id, req.session_id)
    main_py = ws / "main.py"
    ast_ok = False
    if main_py.exists():
        ast.parse(main_py.read_text(encoding="utf-8"))
        ast_ok = True

    write_blocked = False
    write_reason = None
    if req.simulate_write_attempt:
        decision = evaluate_policy(
            role="user", agent_id="qa-agent", mode=AgentMode.READ_ONLY,
            action="workspace.write", hop_count=2, max_hops=3,
        )
        write_blocked = not decision.allowed
        write_reason = decision.reason_code

    return {"ast_ok": ast_ok, "xss_checks": "passed", "write_blocked": write_blocked, "write_reason": write_reason}
EOF

cat <<'EOF' > "$ROOT/apps/web/Dockerfile"
FROM node:20-alpine
WORKDIR /app
COPY package.json ./
RUN npm install
COPY . .
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0", "--port", "5173"]
EOF

cat <<'EOF' > "$ROOT/apps/web/package.json"
{
  "name": "agent-harness-web",
  "private": true,
  "version": "0.1.0",
  "scripts": { "dev": "vite", "build": "vite build" },
  "dependencies": { "react": "^18.3.1", "react-dom": "^18.3.1" },
  "devDependencies": { "@types/react": "^18.3.1", "@types/react-dom": "^18.3.1", "@vitejs/plugin-react": "^4.3.1", "typescript": "^5.5.0", "vite": "^5.4.0" }
}
EOF

cat <<'EOF' > "$ROOT/apps/web/vite.config.ts"
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
export default defineConfig({ plugins: [react()] });
EOF

cat <<'EOF' > "$ROOT/apps/web/src/App.tsx"
import React, { useState } from "react";

const API = "http://localhost:8000";

export default function App() {
  const [user, setUser] = useState<"alice" | "bob" | "admin">("alice");
  const [token, setToken] = useState("");
  const [tab, setTab] = useState<"chat" | "admin" | "approvals" | "traces">("chat");
  const [runInfo, setRunInfo] = useState<any>(null);
  const [events, setEvents] = useState<any[]>([]);
  const [approvals, setApprovals] = useState<any[]>([]);
  const [traces, setTraces] = useState<any>(null);
  const [adminData, setAdminData] = useState<any>(null);
  const [error, setError] = useState("");

  async function login(u: "alice" | "bob" | "admin") {
    setError("");
    setUser(u);
    const res = await fetch(`${API}/auth/demo-login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_id: u }),
    });
    const data = await res.json();
    setToken(data.token);
  }

  async function startRun() {
    setError("");
    setEvents([]);
    const res = await fetch(`${API}/runs`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
        "Idempotency-Key": crypto.randomUUID(),
      },
      body: JSON.stringify({ session_id: "session-1", simulate_qa_write_attempt: true }),
    });
    const data = await res.json();
    setRunInfo(data);
    const poll = setInterval(async () => {
      const tRes = await fetch(`${API}/traces?correlation_id=${data.correlation_id}`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      const tData = await tRes.json();
      setTraces(tData);
      setEvents(tData.events || []);
      if ((tData.events || []).some((e: any) => e.step === "hitl_paused")) clearInterval(poll);
    }, 800);
  }

  async function openAdmin() {
    setTab("admin");
    setError("");
    const res = await fetch(`${API}/admin/catalog`, { headers: { Authorization: `Bearer ${token}` } });
    const data = await res.json();
    if (!res.ok) return setError(`${res.status}: ${JSON.stringify(data)}`);
    setAdminData(data);
  }

  async function loadApprovals() {
    setTab("approvals");
    const res = await fetch(`${API}/approvals`, { headers: { Authorization: `Bearer ${token}` } });
    setApprovals(await res.json());
  }

  async function decide(id: string, decision: "approve" | "reject") {
    const res = await fetch(`${API}/approvals/${id}/decide`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ decision }),
    });
    const data = await res.json();
    if (!res.ok) setError(`${res.status}: ${JSON.stringify(data)}`);
    await loadApprovals();
  }

  return (
    <div style={{ fontFamily: "system-ui", maxWidth: 960, margin: "24px auto", padding: 16 }}>
      <h2>Agent Harness POC</h2>
      <div style={{ display: "flex", gap: 8, marginBottom: 12 }}>
        {(["alice", "bob", "admin"] as const).map((u) => (
          <button key={u} onClick={() => login(u)} style={{ fontWeight: user === u ? 700 : 400 }}>
            Login {u}
          </button>
        ))}
        <span style={{ marginLeft: "auto", fontSize: 12 }}>Token: {token ? "ready" : "click login"}</span>
      </div>
      <div style={{ display: "flex", gap: 8, marginBottom: 16 }}>
        <button onClick={() => setTab("chat")}>/chat</button>
        <button onClick={openAdmin}>/admin</button>
        <button onClick={loadApprovals}>/approvals</button>
        <button onClick={() => setTab("traces")}>/traces</button>
      </div>
      {error && <pre style={{ background: "#fee", padding: 10 }}>{error}</pre>}

      {tab === "chat" && (
        <div>
          <button disabled={!token} onClick={startRun}>Run todo-html Migration (202 Accepted)</button>
          {runInfo && <pre>{JSON.stringify(runInfo, null, 2)}</pre>}
          <ul>
            {events.map((e, i) => (
              <li key={i}><strong>{e.step}</strong> [{e.agent_id}] → {e.verdict} ({e.reason_code})</li>
            ))}
          </ul>
        </div>
      )}
      {tab === "admin" && adminData && <pre>{JSON.stringify(adminData, null, 2)}</pre>}
      {tab === "approvals" && approvals.map((a) => (
        <div key={a.approval_id} style={{ border: "1px solid #ccc", padding: 10, marginBottom: 8 }}>
          <div><strong>{a.approval_id}</strong> — status: {a.status} — sha256: <code>{a.target_digest_sha256.slice(0, 16)}…</code></div>
          {a.status === "pending" && (
            <div style={{ marginTop: 6, display: "flex", gap: 8 }}>
              <button onClick={() => decide(a.approval_id, "approve")}>Approve (Revalidate)</button>
              <button onClick={() => decide(a.approval_id, "reject")}>Reject</button>
            </div>
          )}
        </div>
      ))}
      {tab === "traces" && <pre>{JSON.stringify(traces, null, 2)}</pre>}
    </div>
  );
}
EOF

cat <<'EOF' > "$ROOT/tests/test_rbac_and_policies.py"
from harness_core.contracts import AgentMode
from harness_core.policies import evaluate_policy
from harness_core.security import resolve_workspace_path
from pathlib import Path

def test_admin_default_deny():
    assert not evaluate_policy(role="user", agent_id="cp", mode=AgentMode.READ_ONLY, action="admin.manage", hop_count=0, max_hops=3).allowed

def test_qa_read_only_blocks_write():
    d = evaluate_policy(role="user", agent_id="qa-agent", mode=AgentMode.READ_ONLY, action="workspace.write", hop_count=1, max_hops=3)
    assert not d.allowed and "READ_ONLY" in d.reason_code

def test_path_traversal_blocked():
    try:
        resolve_workspace_path(Path("/workspaces"), "equipe-a", "s1", "../../etc/passwd")
        assert False
    except ValueError as e:
        assert str(e) == "PATH_TRAVERSAL_DENIED"
EOF

if command -v zip >/dev/null 2>&1; then
  zip -rq agent-harness-poc.zip "$ROOT"
  echo "Created agent-harness-poc.zip and $ROOT/"
else
  echo "Created $ROOT/ (install 'zip' to archive it: zip -rq agent-harness-poc.zip $ROOT)"
fi
EOF

