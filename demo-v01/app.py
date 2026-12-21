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

app = FastAPI(title="Federated Agentic Platform - POC", version="0.1.0")

WORKSPACES_ROOT = Path("./storage/workspaces")

# --- Comptes de démo (en prod : JWT / OIDC) ---
DEMO_USERS = {
    "alice-token": {"user_id": "alice", "tenant_id": "equipe-a", "role": "user"},
    "bob-token": {"user_id": "bob", "tenant_id": "equipe-b", "role": "user"},
    "admin-token": {"user_id": "admin", "tenant_id": "platform", "role": "admin"},
}

# --- Catalogue géré par l'Admin ---
AGENT_CATALOG = {
    "dev-agent": {
        "name": "dev-agent",
        "version": "1.0.0",
        "enabled": True,
        "mode": "rw_sandbox",
        "max_hops": 2,
        "capabilities": ["repo:read", "repo:write_sandbox", "migrate:html_to_fastapi"],
    },
    "qa-agent": {
        "name": "qa-agent",
        "version": "1.0.0",
        "enabled": True,
        "mode": "read_only",
        "max_hops": 2,
        "capabilities": ["code:review", "security:xss_check"],
    },
}

# --- Historique isolé par (tenant_id, session_id) ---
SESSION_MESSAGES: dict[tuple[str, str], list[dict]] = {}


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


# --- API Admin (RBAC strict) ---
class AgentUpdate(BaseModel):
    enabled: bool | None = None
    max_hops: int | None = Field(default=None, ge=1, le=5)


@app.get("/api/admin/catalog")
def get_catalog(admin: dict = Depends(require_admin)) -> dict:
    return {"agents": list(AGENT_CATALOG.values())}


@app.patch("/api/admin/catalog/{agent_name}")
def update_agent(
    agent_name: str,
    payload: AgentUpdate,
    admin: dict = Depends(require_admin),
) -> dict:
    if agent_name not in AGENT_CATALOG:
        raise HTTPException(status_code=404, detail="Agent introuvable")
    if payload.enabled is not None:
        AGENT_CATALOG[agent_name]["enabled"] = payload.enabled
    if payload.max_hops is not None:
        AGENT_CATALOG[agent_name]["max_hops"] = payload.max_hops
    return AGENT_CATALOG[agent_name]


# --- API Chat & Streaming SSE ---
@app.get("/api/chat/history")
def get_history(
    session_id: str = Query("session-1"),
    user: dict = Depends(get_current_user),
) -> dict:
    key = (user["tenant_id"], safe_seg(session_id))
    return {"tenant_id": user["tenant_id"], "session_id": safe_seg(session_id), "messages": SESSION_MESSAGES.get(key, [])}


@app.get("/api/chat/stream")
async def chat_stream(
    message: str = Query(..., min_length=1),
    session_id: str = Query("session-1"),
    token: str = Query(...),
) -> StreamingResponse:
    user = resolve_user(token)
    tenant_id = user["tenant_id"]
    sess = safe_seg(session_id)
    key = (tenant_id, sess)
    corr_id = f"corr_{uuid.uuid4().hex[:8]}"

    SESSION_MESSAGES.setdefault(key, []).append(
        {"role": "user", "author": user["user_id"], "text": message, "correlation_id": corr_id}
    )

    async def event_gen() -> AsyncGenerator[str, None]:
        def sse(event: str, data: dict) -> str:
            return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

        yield sse("step", {"stage": "started", "correlation_id": corr_id, "text": f"Session isolée : {tenant_id}/{sess}"})
        await asyncio.sleep(0.4)

        dev_cfg = AGENT_CATALOG["dev-agent"]
        if not dev_cfg["enabled"]:
            yield sse("error", {"text": "dev-agent est désactivé par l'administrateur."})
            return

        yield sse("step", {"stage": "dev-agent", "text": "dev-agent analyse la demande et prépare FastAPI + Jinja2..."})
        await asyncio.sleep(0.6)

        # Création réelle du workspace isolé
        ws = WORKSPACES_ROOT / safe_seg(tenant_id) / sess / "todo-html"
        (ws / "templates").mkdir(parents=True, exist_ok=True)
        (ws / "main.py").write_text(
            "from fastapi import FastAPI\napp = FastAPI()\nTODOS = []\n\n@app.get('/todos')\ndef list_todos():\n    return TODOS\n",
            encoding="utf-8",
        )
        (ws / "templates" / "index.html").write_text(
            "<!doctype html><html><body><h1>Todo FastAPI</h1></body></html>\n",
            encoding="utf-8",
        )
        yield sse("step", {"stage": "dev-agent-done", "text": f"Fichiers écrits dans {ws} (main.py, templates/index.html)"})
        await asyncio.sleep(0.4)

        qa_cfg = AGENT_CATALOG["qa-agent"]
        if qa_cfg["enabled"]:
            yield sse("step", {"stage": "qa-agent", "text": "qa-agent inspecte le workspace en lecture seule (AST, routes, XSS)..."})
            await asyncio.sleep(0.5)
            qa_report = "QA OK : syntaxe valide, aucune faille XSS évidente. Recommandation : remplacer la liste en mémoire par SQLite."
            yield sse("step", {"stage": "qa-agent-done", "text": qa_report})
        else:
            qa_report = "qa-agent désactivé par l'administrateur (revue ignorée)."
            yield sse("step", {"stage": "qa-agent-skip", "text": qa_report})

        final_msg = f"Migration terminée ({corr_id}). Workspace : {ws}. {qa_report}"
        SESSION_MESSAGES[key].append(
            {"role": "assistant", "author": "orchestrator", "text": final_msg, "correlation_id": corr_id}
        )
        yield sse("done", {"text": final_msg, "workspace": str(ws), "correlation_id": corr_id})

    return StreamingResponse(event_gen(), media_type="text/event-stream")


# --- UI Unique (2 vues : /chat et /admin) ---
BASE_HTML = """<!doctype html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <title>Plateforme Agentique Fédérée</title>
  <style>
    body { font-family: system-ui, sans-serif; margin: 0; background: #0f172a; color: #e2e8f0; }
    header { display: flex; justify-content: space-between; align-items: center; padding: 14px 24px; background: #1e293b; border-bottom: 1px solid #334155; }
    nav a { color: #93c5fd; margin-left: 16px; text-decoration: none; font-weight: 600; }
    main { max-width: 900px; margin: 28px auto; padding: 0 20px; }
    .card { background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 18px; margin-bottom: 16px; }
    select, input, button { padding: 8px 12px; border-radius: 6px; border: 1px solid #475569; background: #0f172a; color: #e2e8f0; }
    button { background: #2563eb; border: none; cursor: pointer; font-weight: 600; }
    button:hover { background: #1d4ed8; }
    .log { font-family: monospace; font-size: 13px; background: #020617; padding: 12px; border-radius: 8px; max-height: 260px; overflow-y: auto; }
    .msg { padding: 8px 12px; border-radius: 8px; margin: 6px 0; }
    .user { background: #1e3a8a; }
    .assistant { background: #334155; }
    .err { color: #f87171; }
  </style>
</head>
<body>
  <header>
    <strong>Plateforme Agentique Fédérée (POC)</strong>
    <nav>
      <a href="/chat">Chat Utilisateurs</a>
      <a href="/admin">Console Admin</a>
    </nav>
  </header>
  <main>__CONTENT__</main>
</body>
</html>"""


@app.get("/", response_class=HTMLResponse)
def root() -> str:
    return BASE_HTML.replace("__CONTENT__", """
      <div class="card">
        <h2>Choisir une vue</h2>
        <p><a href="/chat" style="color:#60a5fa">/chat</a> — Espace Alice &amp; Bob (chat temps réel + workspaces isolés)</p>
        <p><a href="/admin" style="color:#60a5fa">/admin</a> — Console Administrateur (catalogue d'agents &amp; gouvernance)</p>
      </div>
    """)


@app.get("/chat", response_class=HTMLResponse)
def chat_page() -> str:
    content = """
    <div class="card">
      <h2>Chat Temps Réel (Alice / Bob)</h2>
      <div style="display:flex; gap:10px; flex-wrap:wrap; margin-bottom:12px;">
        <select id="token">
          <option value="alice-token">Alice (equipe-a)</option>
          <option value="bob-token">Bob (equipe-b)</option>
        </select>
        <input id="session" value="session-1" placeholder="session_id" />
        <button onclick="loadHistory()">Charger l'historique</button>
      </div>
      <div id="messages"></div>
      <div style="display:flex; gap:10px; margin-top:12px;">
        <input id="prompt" style="flex:1" value="Migre l'app todo-html vers FastAPI + Jinja2" />
        <button onclick="sendMessage()">Envoyer</button>
      </div>
    </div>
    <div class="card">
      <h3>Flux d'exécution en direct (SSE)</h3>
      <div id="logs" class="log">En attente d'une mission...</div>
    </div>
    <script>
      async function loadHistory() {
        const token = document.getElementById('token').value;
        const session = document.getElementById('session').value;
        const res = await fetch('/api/chat/history?session_id=' + encodeURIComponent(session), {
          headers: { 'X-Demo-Token': token }
        });
        const data = await res.json();
        const box = document.getElementById('messages');
        box.innerHTML = '';
        (data.messages || []).forEach(m => {
          const div = document.createElement('div');
          div.className = 'msg ' + m.role;
          div.textContent = '[' + m.author + '] ' + m.text;
          box.appendChild(div);
        });
      }

      function sendMessage() {
        const token = document.getElementById('token').value;
        const session = document.getElementById('session').value;
        const msg = document.getElementById('prompt').value.trim();
        if (!msg) return;
        const logs = document.getElementById('logs');
        logs.innerHTML = '';
        const url = `/api/chat/stream?token=${encodeURIComponent(token)}&session_id=${encodeURIComponent(session)}&message=${encodeURIComponent(msg)}`;
        const es = new EventSource(url);
        es.addEventListener('step', e => {
          const d = JSON.parse(e.data);
          logs.innerHTML += `<div>[${d.stage}] ${d.text}</div>`;
        });
        es.addEventListener('error', e => {
          if (e.data) logs.innerHTML += `<div class="err">[erreur] ${JSON.parse(e.data).text}</div>`;
          es.close();
        });
        es.addEventListener('done', e => {
          const d = JSON.parse(e.data);
          logs.innerHTML += `<div style="color:#4ade80">[done] ${d.text}</div>`;
          es.close();
          loadHistory();
        });
      }
      loadHistory();
    </script>
    """
    return BASE_HTML.replace("__CONTENT__", content)


@app.get("/admin", response_class=HTMLResponse)
def admin_page() -> str:
    content = """
    <div class="card">
      <h2>Console Admin — Catalogue d'agents</h2>
      <div style="display:flex; gap:10px; margin-bottom:12px;">
        <select id="adminToken">
          <option value="admin-token">Admin (role=admin)</option>
          <option value="alice-token">Alice (test 403 Forbidden)</option>
        </select>
        <button onclick="loadCatalog()">Charger le catalogue</button>
      </div>
      <div id="catalog"></div>
    </div>
    <script>
      async function loadCatalog() {
        const token = document.getElementById('adminToken').value;
        const box = document.getElementById('catalog');
        const res = await fetch('/api/admin/catalog', { headers: { 'X-Demo-Token': token } });
        if (!res.ok) {
          box.innerHTML = `<p class="err">Erreur ${res.status} : accès refusé par la Gateway.</p>`;
          return;
        }
        const data = await res.json();
        box.innerHTML = data.agents.map(a => `
          <div class="card" style="background:#0f172a">
            <strong>${a.name}</strong> (v${a.version}) — mode: <code>${a.mode}</code> — max_hops: <strong>${a.max_hops}</strong><br/>
            <small>${a.capabilities.join(', ')}</small><br/><br/>
            <button onclick="toggleAgent('${a.name}', ${!a.enabled})">
              ${a.enabled ? 'Désactiver' : 'Activer'}
            </button>
          </div>
        `).join('');
      }
      async function toggleAgent(name, enabled) {
        const token = document.getElementById('adminToken').value;
        await fetch('/api/admin/catalog/' + name, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json', 'X-Demo-Token': token },
          body: JSON.stringify({ enabled })
        });
        loadCatalog();
      }
      loadCatalog();
    </script>
    """
    return BASE_HTML.replace("__CONTENT__", content)

