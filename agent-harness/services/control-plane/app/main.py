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
