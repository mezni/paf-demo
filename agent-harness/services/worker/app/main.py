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
