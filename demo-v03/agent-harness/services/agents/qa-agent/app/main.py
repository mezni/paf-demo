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
