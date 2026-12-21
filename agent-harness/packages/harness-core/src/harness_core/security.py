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
