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
