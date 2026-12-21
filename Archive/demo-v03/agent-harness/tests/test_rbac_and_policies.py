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
