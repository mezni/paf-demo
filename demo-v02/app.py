import asyncio
import json
import re
import time
import uuid
from pathlib import Path
from typing import AsyncGenerator

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

app = FastAPI(title="Federated Agentic Platform - Demo 3 Steps", version="0.2.0")

WORKSPACES_ROOT = Path("./storage/workspaces")

DEMO_USERS = {
    "alice-token": {"user_id": "alice", "tenant_id": "equipe-a", "role": "user"},
    "bob-token": {"user_id": "bob", "tenant_id": "equipe-b", "role": "user"},
    "admin-token": {"user_id": "admin", "tenant_id": "platform", "role": "admin"},
}

# Catalogue initial créé par l'Admin
AGENT_CATALOG: dict[str, dict] = {
    "dev-agent": {
        "name": "dev-agent",
        "version": "1.0.0",
        "endpoint_url": "http://dev-agent:8001/invoke",
        "mode": "rw_sandbox",
        "max_hops": 2,
        "enabled": True,
        "capabilities": ["migrate:html_to_fastapi", "code:unit_tests"],
    },
    "qa-agent": {
        "name": "qa-agent",
        "version": "1.0.0",
        "endpoint_url": "http://qa-agent:8002/invoke",
        "mode": "read_only",
        "max_hops": 2,
        "enabled": True,
        "capabilities": ["code:review", "security:xss_check"],
    },
}

# Historique isolé par (tenant_id, session_id)
SESSION_MESSAGES: dict[tuple[str, str], list[dict]] = {}

# Traces corrélées (en prod : PostgreSQL + OpenTelemetry)
TRACES: list[dict] = []


def safe_seg(val: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", val)[:64] or "default"


def resolve_user(token: str | None) -> dict:
    if not token or token not in DEMO_USERS:
        raise HTTPException(status_code=401, detail="Token invalide ou manquant")
    return DEMO_USERS[token]


def get_current_user(x_demo_token: str | None = Header(default=None)) -> dict:
    return resolve_user(x_demo_token)


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Accès réservé à l'administrateur")
    return user


def record_trace(
    *,
    correlation_id: str,
    tenant_id: str,
    session_id: str,
    agent: str,
    stage: str,
    hop_count: int,
    status: str,
    latency_ms: int,
    detail: str,
) -> dict:
    entry = {
        "id": uuid.uuid4().hex[:8],
        "timestamp": time.strftime("%H:%M:%S"),
        "correlation_id": correlation_id,
        "tenant_id": tenant_id,
        "session_id": session_id,
        "agent": agent,
        "stage": stage,
        "hop_count": hop_count,
        "status": status,
        "latency_ms": latency_ms,
        "detail": detail,
    }
    TRACES.append(entry)
    return entry


# --- Étape 1 : Admin crée / gère les agents ---
class AgentCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=40)
    version: str = Field("1.0.0", min_length=1, max_length=20)
    endpoint_url: str = Field("http://agent:8001/invoke", min_length=1)
    mode: str = Field("rw_sandbox", pattern="^(rw_sandbox|read_only)$")
    max_hops: int = Field(2, ge=1, le=5)
    capabilities: list[str] = Field(default_factory=lambda: ["repo:read"])


class AgentPatch(BaseModel):
    enabled: bool | None = None
    max_hops: int | None = Field(default=None, ge=1, le=5)


@app.get("/api/admin/agents")
def list_agents(user: dict = Depends(get_current_user)) -> dict:
    # Les utilisateurs ne voient que les agents actifs (pour le sélecteur du chat)
    agents = list(AGENT_CATALOG.values())
    if user["role"] != "admin":
        agents = [a for a in agents if a["enabled"]]
    return {"agents": agents}


@app.post("/api/admin/agents", status_code=201)
def create_agent(payload: AgentCreate, admin: dict = Depends(require_admin)) -> dict:
    name = safe_seg(payload.name).lower()
    if name in AGENT_CATALOG:
        raise HTTPException(status_code=409, detail="Agent déjà existant")
    record = {
        "name": name,
        "version": payload.version,
        "endpoint_url": payload.endpoint_url,
        "mode": payload.mode,
        "max_hops": payload.max_hops,
        "enabled": True,
        "capabilities": payload.capabilities,
    }
    AGENT_CATALOG[name] = record
    record_trace(
        correlation_id=f"admin_{uuid.uuid4().hex[:8]}",
        tenant_id="platform",
        session_id="admin-catalog",
        agent=name,
        stage="catalog.created",
        hop_count=0,
        status="ok",
        latency_ms=1,
        detail=f"Créé par {admin['user_id']} (mode={payload.mode}, max_hops={payload.max_hops})",
    )
    return record


@app.patch("/api/admin/agents/{agent_name}")
def patch_agent(agent_name: str, payload: AgentPatch, admin: dict = Depends(require_admin)) -> dict:
    if agent_name not in AGENT_CATALOG:
        raise HTTPException(status_code=404, detail="Agent introuvable")
    if payload.enabled is not None:
        AGENT_CATALOG[agent_name]["enabled"] = payload.enabled
    if payload.max_hops is not None:
        AGENT_CATALOG[agent_name]["max_hops"] = payload.max_hops
    return AGENT_CATALOG[agent_name]


# --- Étape 2 : Chat utilisateur + exécution isolée ---
@app.get("/api/chat/history")
def get_history(session_id: str = Query("session-1"), user: dict = Depends(get_current_user)) -> dict:
    sess = safe_seg(session_id)
    key = (user["tenant_id"], sess)
    return {"tenant_id": user["tenant_id"], "session_id": sess, "messages": SESSION_MESSAGES.get(key, [])}


def execute_agent_task(agent_name: str, task: str, workspace: Path) -> tuple[str, list[str]]:
    lower = task.lower()
    (workspace / "templates").mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    if "test" in lower or "unit" in lower:
        test_file = workspace / "test_todos.py"
        test_file.write_text(
            "def test_placeholder_todo():\n    todos = [{'id': 1, 'title': 'Test', 'done': False}]\n    assert len(todos) == 1\n",
            encoding="utf-8",
        )
        written.append("test_todos.py")
        return f"[{agent_name}] Tests unitaires générés pour : {task}", written

    if "fastapi" in lower or "migr" in lower:
        (workspace / "main.py").write_text(
            "from fastapi import FastAPI\napp = FastAPI(title='Todo Migrated')\nTODOS = []\n\n@app.get('/todos')\ndef list_todos():\n    return TODOS\n",
            encoding="utf-8",
        )
        (workspace / "templates" / "index.html").write_text(
            "<!doctype html><html><body><h1>Todo FastAPI</h1></body></html>\n",
            encoding="utf-8",
        )
        written.extend(["main.py", "templates/index.html"])
        return f"[{agent_name}] Migration FastAPI + HTML produite pour : {task}", written

    note_file = workspace / "agent_notes.md"
    note_file.write_text(f"# {agent_name}\n\nDemande : {task}\n", encoding="utf-8")
    written.append("agent_notes.md")
    return f"[{agent_name}] Traitement terminé pour : {task}", written


@app.get("/api/chat/stream")
async def chat_stream(
    message: str = Query(..., min_length=1),
    agent_name: str = Query("dev-agent"),
    session_id: str = Query("session-1"),
    token: str = Query(...),
) -> StreamingResponse:
    user = resolve_user(token)
    tenant_id = user["tenant_id"]
    sess = safe_seg(session_id)
    key = (tenant_id, sess)
    corr_id = f"corr_{uuid.uuid4().hex[:8]}"

    SESSION_MESSAGES.setdefault(key, []).append(
        {"role": "user", "author": user["user_id"], "text": f"[{agent_name}] {message}", "correlation_id": corr_id}
    )

    async def event_gen() -> AsyncGenerator[str, None]:
        def sse(event: str, payload: dict) -> str:
            return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

        t0 = time.perf_counter()
        agent_cfg = AGENT_CATALOG.get(agent_name)
        if not agent_cfg or not agent_cfg["enabled"]:
            tr = record_trace(
                correlation_id=corr_id,
                tenant_id=tenant_id,
                session_id=sess,
                agent=agent_name,
                stage="gateway.reject",
                hop_count=0,
                status="blocked",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                detail="Agent inexistant ou désactivé par l'Admin",
            )
            yield sse("trace", tr)
            yield sse("error", {"text": f"Agent '{agent_name}' indisponible."})
            return

        hop = 1
        if hop > agent_cfg["max_hops"]:
            tr = record_trace(
                correlation_id=corr_id,
                tenant_id=tenant_id,
                session_id=sess,
                agent=agent_name,
                stage="gateway.max_hops",
                hop_count=hop,
                status="409_conflict",
                latency_ms=1,
                detail="max_hops dépassé",
            )
            yield sse("trace", tr)
            yield sse("error", {"text": "max_hops atteint"})
            return

        tr_start = record_trace(
            correlation_id=corr_id,
            tenant_id=tenant_id,
            session_id=sess,
            agent="gateway",
            stage="route.dispatch",
            hop_count=0,
            status="ok",
            latency_ms=2,
            detail=f"Routage vers {agent_name} ({agent_cfg['mode']})",
        )
        yield sse("trace", tr_start)
        await asyncio.sleep(0.35)

        step_t0 = time.perf_counter()
        ws = WORKSPACES_ROOT / safe_seg(tenant_id) / sess / "todo-app"
        summary, files = execute_agent_task(agent_name, message, ws)
        await asyncio.sleep(0.45)

        tr_agent = record_trace(
            correlation_id=corr_id,
            tenant_id=tenant_id,
            session_id=sess,
            agent=agent_name,
            stage="agent.invoke",
            hop_count=hop,
            status="ok",
            latency_ms=int((time.perf_counter() - step_t0) * 1000),
            detail=f"Fichiers: {', '.join(files) or 'aucun'} | ws={ws}",
        )
        yield sse("trace", tr_agent)

        final_text = f"{summary} | Fichiers: {files} | corr={corr_id}"
        SESSION_MESSAGES[key].append(
            {"role": "assistant", "author": agent_name, "text": final_text, "correlation_id": corr_id}
        )
        yield sse("done", {"text": final_text, "correlation_id": corr_id, "workspace": str(ws)})

    return StreamingResponse(event_gen(), media_type="text/event-stream")


# --- Étape 3 : Consultation des traces ---
@app.get("/api/traces")
def get_traces(
    correlation_id: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
) -> dict:
    rows = TRACES
    if user["role"] != "admin":
        rows = [r for r in rows if r["tenant_id"] == user["tenant_id"]]
    if correlation_id:
        rows = [r for r in rows if r["correlation_id"] == correlation_id]
    return {"traces": list(reversed(rows[-200:]))}


# --- UI Unique (3 vues : /chat, /admin, /traces) ---
BASE_HTML = """<!doctype html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <title>Federated Agentic Platform — Demo</title>
  <style>
    body { font-family: system-ui, sans-serif; margin: 0; background: #0f172a; color: #e2e8f0; }
    header { display: flex; justify-content: space-between; align-items: center; padding: 14px 24px; background: #1e293b; border-bottom: 1px solid #334155; }
    nav a { color: #93c5fd; margin-left: 16px; text-decoration: none; font-weight: 600; }
    main { max-width: 1000px; margin: 24px auto; padding: 0 20px; }
    .card { background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 18px; margin-bottom: 16px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; }
    input, select, button { padding: 8px 12px; border-radius: 6px; border: 1px solid #475569; background: #0f172a; color: #e2e8f0; }
    button { background: #2563eb; border: none; cursor: pointer; font-weight: 600; }
    button:hover { background: #1d4ed8; }
    table { width: 100%; border-collapse: collapse; font-size: 13px; }
    th, td { text-align: left; padding: 8px; border-bottom: 1px solid #334155; }
    .err { color: #f87171; }
    .ok { color: #4ade80; }
    .msg { padding: 8px 12px; border-radius: 8px; margin: 6px 0; background: #0f172a; }
  </style>
</head>
<body>
  <header>
    <strong>Federated Agentic Platform (3-Step Demo)</strong>
    <nav>
      <a href="/admin">1. Admin (Agents)</a>
      <a href="/chat">2. Chat (Demandes)</a>
      <a href="/traces">3. Traces</a>
    </nav>
  </header>
  <main>__BODY__</main>
</body>
</html>"""


@app.get("/", response_class=HTMLResponse)
def root() -> str:
    return BASE_HTML.replace("__BODY__", """
      <div class="card">
        <h2>Parcours de démonstration</h2>
        <p>1. <a href="/admin" style="color:#60a5fa">Créer un agent</a> (ex. <code>dev-agent</code>)</p>
        <p>2. <a href="/chat" style="color:#60a5fa">Envoyer une demande</a> (ex. <em>add unit tests</em>, <em>migrer vers FastAPI</em>)</p>
        <p>3. <a href="/traces" style="color:#60a5fa">Inspecter les traces</a> corrélées par <code>correlation_id</code></p>
      </div>
    """)


@app.get("/admin", response_class=HTMLResponse)
def admin_view() -> str:
    body = """
    <div class="card">
      <h2>1. Admin — Créer un agent fédéré</h2>
      <div style="display:flex; gap:10px; margin-bottom:12px;">
        <select id="adminToken">
          <option value="admin-token">Admin (role=admin)</option>
          <option value="alice-token">Alice (test 403)</option>
        </select>
        <button onclick="refreshAdmin()">Charger</button>
      </div>
      <div class="grid" style="margin-bottom:10px;">
        <input id="name" placeholder="nom (ex: sec-agent)" />
        <input id="endpoint" value="http://sec-agent:8003/invoke" placeholder="endpoint_url" />
        <select id="mode">
          <option value="rw_sandbox">rw_sandbox</option>
          <option value="read_only">read_only</option>
        </select>
        <input id="maxHops" type="number" value="2" min="1" max="5" />
        <input id="caps" value="code:unit_tests,migrate:html_to_fastapi" placeholder="capabilities" />
      </div>
      <button onclick="createAgent()">Créer l'agent</button>
      <p id="adminStatus"></p>
    </div>
    <div class="card">
      <h3>Catalogue actif</h3>
      <div id="agentsList"></div>
    </div>
    <script>
      function token() { return document.getElementById('adminToken').value; }
      async function refreshAdmin() {
        const res = await fetch('/api/admin/agents', { headers: { 'X-Demo-Token': token() } });
        const data = await res.json();
        const box = document.getElementById('agentsList');
        if (!res.ok) { box.innerHTML = `<p class="err">Erreur ${res.status}: ${data.detail}</p>`; return; }
        box.innerHTML = (data.agents || []).map(a => `
          <div class="msg">
            <strong>${a.name}</strong> (v${a.version}) — <code>${a.mode}</code> — max_hops=${a.max_hops} —
            <span class="${a.enabled ? 'ok' : 'err'}">${a.enabled ? 'ACTIF' : 'INACTIF'}</span><br/>
            <small>${a.endpoint_url} | ${(a.capabilities || []).join(', ')}</small><br/>
            <button style="margin-top:6px" onclick="toggle('${a.name}', ${!a.enabled})">${a.enabled ? 'Désactiver' : 'Activer'}</button>
          </div>
        `).join('');
      }
      async function createAgent() {
        const payload = {
          name: document.getElementById('name').value.trim(),
          endpoint_url: document.getElementById('endpoint').value.trim(),
          mode: document.getElementById('mode').value,
          max_hops: Number(document.getElementById('maxHops').value),
          capabilities: document.getElementById('caps').value.split(',').map(s => s.trim()).filter(Boolean)
        };
        const res = await fetch('/api/admin/agents', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Demo-Token': token() },
          body: JSON.stringify(payload)
        });
        const data = await res.json();
        const st = document.getElementById('adminStatus');
        if (!res.ok) { st.className = 'err'; st.textContent = `Erreur ${res.status}: ${data.detail}`; return; }
        st.className = 'ok'; st.textContent = `Agent '${data.name}' enregistré.`;
        refreshAdmin();
      }
      async function toggle(name, enabled) {
        await fetch('/api/admin/agents/' + encodeURIComponent(name), {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json', 'X-Demo-Token': token() },
          body: JSON.stringify({ enabled })
        });
        refreshAdmin();
      }
      refreshAdmin();
    </script>
    """
    return BASE_HTML.replace("__BODY__", body)


@app.get("/chat", response_class=HTMLResponse)
def chat_view() -> str:
    body = """
    <div class="card">
      <h2>2. Chat Utilisateur — Envoyer une demande</h2>
      <div style="display:flex; gap:10px; flex-wrap:wrap; margin-bottom:10px;">
        <select id="userToken" onchange="loadAgentsAndHistory()">
          <option value="alice-token">Alice (equipe-a)</option>
          <option value="bob-token">Bob (equipe-b)</option>
        </select>
        <select id="agentSelect"></select>
        <input id="sessionId" value="session-1" />
        <button onclick="loadAgentsAndHistory()">Charger</button>
      </div>
      <div id="history"></div>
      <div style="display:flex; gap:10px; margin-top:10px;">
        <input id="prompt" style="flex:1" value="add unit tests and migrate to FastAPI" />
        <button onclick="sendPrompt()">Envoyer</button>
      </div>
      <p id="lastCorr" style="font-size:13px; color:#93c5fd;"></p>
    </div>
    <div class="card">
      <h3>Traces temps réel de la requête</h3>
      <div id="liveTraces"></div>
    </div>
    <script>
      function t() { return document.getElementById('userToken').value; }
      async function loadAgentsAndHistory() {
        const rAgents = await fetch('/api/admin/agents', { headers: { 'X-Demo-Token': t() } });
        const dAgents = await rAgents.json();
        const sel = document.getElementById('agentSelect');
        sel.innerHTML = (dAgents.agents || []).map(a => `<option value="${a.name}">${a.name} (${a.mode})</option>`).join('');

        const sess = document.getElementById('sessionId').value;
        const rHist = await fetch('/api/chat/history?session_id=' + encodeURIComponent(sess), { headers: { 'X-Demo-Token': t() } });
        const dHist = await rHist.json();
        document.getElementById('history').innerHTML = (dHist.messages || []).map(m =>
          `<div class="msg"><strong>[${m.author}]</strong> ${m.text}</div>`
        ).join('');
      }
      function sendPrompt() {
        const msg = document.getElementById('prompt').value.trim();
        if (!msg) return;
        const agent = document.getElementById('agentSelect').value || 'dev-agent';
        const sess = document.getElementById('sessionId').value;
        const live = document.getElementById('liveTraces');
        live.innerHTML = '';
        const url = `/api/chat/stream?token=${encodeURIComponent(t())}&agent_name=${encodeURIComponent(agent)}&session_id=${encodeURIComponent(sess)}&message=${encodeURIComponent(msg)}`;
        const es = new EventSource(url);
        es.addEventListener('trace', e => {
          const tr = JSON.parse(e.data);
          live.innerHTML += `<div class="msg"><code>${tr.correlation_id}</code> | <strong>${tr.agent}</strong> | ${tr.stage} | hop=${tr.hop_count} | ${tr.latency_ms}ms | ${tr.detail}</div>`;
          document.getElementById('lastCorr').innerHTML = `Dernière trace : <a style="color:#60a5fa" href="/traces?correlation_id=${encodeURIComponent(tr.correlation_id)}">${tr.correlation_id}</a>`;
        });
        es.addEventListener('error', e => {
          if (e.data) live.innerHTML += `<div class="msg err">${JSON.parse(e.data).text}</div>`;
          es.close();
        });
        es.addEventListener('done', e => {
          es.close();
          loadAgentsAndHistory();
        });
      }
      loadAgentsAndHistory();
    </script>
    """
    return BASE_HTML.replace("__BODY__", body)


@app.get("/traces", response_class=HTMLResponse)
def traces_view() -> str:
    body = """
    <div class="card">
      <h2>3. Traces d'exécution corrélées</h2>
      <div style="display:flex; gap:10px; flex-wrap:wrap; margin-bottom:12px;">
        <select id="traceToken" onchange="loadTraces()">
          <option value="admin-token">Admin (tous les tenants)</option>
          <option value="alice-token">Alice (equipe-a uniquement)</option>
          <option value="bob-token">Bob (equipe-b uniquement)</option>
        </select>
        <input id="corrFilter" placeholder="filtrer par correlation_id" />
        <button onclick="loadTraces()">Rafraîchir</button>
      </div>
      <table>
        <thead>
          <tr><th>Heure</th><th>Corr ID</th><th>Tenant</th><th>Session</th><th>Agent</th><th>Étape</th><th>Hop</th><th>Statut</th><th>Latence</th><th>Détail</th></tr>
        </thead>
        <tbody id="traceRows"></tbody>
      </table>
    </div>
    <script>
      const params = new URLSearchParams(location.search);
      if (params.get('correlation_id')) document.getElementById('corrFilter').value = params.get('correlation_id');
      async function loadTraces() {
        const token = document.getElementById('traceToken').value;
        const corr = document.getElementById('corrFilter').value.trim();
        const q = corr ? '?correlation_id=' + encodeURIComponent(corr) : '';
        const res = await fetch('/api/traces' + q, { headers: { 'X-Demo-Token': token } });
        const data = await res.json();
        document.getElementById('traceRows').innerHTML = (data.traces || []).map(r => `
          <tr>
            <td>${r.timestamp}</td>
            <td><code>${r.correlation_id}</code></td>
            <td>${r.tenant_id}</td>
            <td>${r.session_id}</td>
            <td>${r.agent}</td>
            <td>${r.stage}</td>
            <td>${r.hop_count}</td>
            <td>${r.status}</td>
            <td>${r.latency_ms}ms</td>
            <td>${r.detail}</td>
          </tr>
        `).join('');
      }
      loadTraces();
    </script>
    """
    return BASE_HTML.replace("__BODY__", body)

