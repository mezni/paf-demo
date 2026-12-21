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
