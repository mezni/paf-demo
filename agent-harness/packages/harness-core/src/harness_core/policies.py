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
