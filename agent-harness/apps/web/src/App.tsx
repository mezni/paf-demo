import React, { useState } from "react";

const API = "http://localhost:8000";

export default function App() {
  const [user, setUser] = useState<"alice" | "bob" | "admin">("alice");
  const [token, setToken] = useState("");
  const [tab, setTab] = useState<"chat" | "admin" | "approvals" | "traces">("chat");
  const [runInfo, setRunInfo] = useState<any>(null);
  const [events, setEvents] = useState<any[]>([]);
  const [approvals, setApprovals] = useState<any[]>([]);
  const [traces, setTraces] = useState<any>(null);
  const [adminData, setAdminData] = useState<any>(null);
  const [error, setError] = useState("");

  async function login(u: "alice" | "bob" | "admin") {
    setError("");
    setUser(u);
    const res = await fetch(`${API}/auth/demo-login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_id: u }),
    });
    const data = await res.json();
    setToken(data.token);
  }

  async function startRun() {
    setError("");
    setEvents([]);
    const res = await fetch(`${API}/runs`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
        "Idempotency-Key": crypto.randomUUID(),
      },
      body: JSON.stringify({ session_id: "session-1", simulate_qa_write_attempt: true }),
    });
    const data = await res.json();
    setRunInfo(data);
    const poll = setInterval(async () => {
      const tRes = await fetch(`${API}/traces?correlation_id=${data.correlation_id}`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      const tData = await tRes.json();
      setTraces(tData);
      setEvents(tData.events || []);
      if ((tData.events || []).some((e: any) => e.step === "hitl_paused")) clearInterval(poll);
    }, 800);
  }

  async function openAdmin() {
    setTab("admin");
    setError("");
    const res = await fetch(`${API}/admin/catalog`, { headers: { Authorization: `Bearer ${token}` } });
    const data = await res.json();
    if (!res.ok) return setError(`${res.status}: ${JSON.stringify(data)}`);
    setAdminData(data);
  }

  async function loadApprovals() {
    setTab("approvals");
    const res = await fetch(`${API}/approvals`, { headers: { Authorization: `Bearer ${token}` } });
    setApprovals(await res.json());
  }

  async function decide(id: string, decision: "approve" | "reject") {
    const res = await fetch(`${API}/approvals/${id}/decide`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ decision }),
    });
    const data = await res.json();
    if (!res.ok) setError(`${res.status}: ${JSON.stringify(data)}`);
    await loadApprovals();
  }

  return (
    <div style={{ fontFamily: "system-ui", maxWidth: 960, margin: "24px auto", padding: 16 }}>
      <h2>Agent Harness POC</h2>
      <div style={{ display: "flex", gap: 8, marginBottom: 12 }}>
        {(["alice", "bob", "admin"] as const).map((u) => (
          <button key={u} onClick={() => login(u)} style={{ fontWeight: user === u ? 700 : 400 }}>
            Login {u}
          </button>
        ))}
        <span style={{ marginLeft: "auto", fontSize: 12 }}>Token: {token ? "ready" : "click login"}</span>
      </div>
      <div style={{ display: "flex", gap: 8, marginBottom: 16 }}>
        <button onClick={() => setTab("chat")}>/chat</button>
        <button onClick={openAdmin}>/admin</button>
        <button onClick={loadApprovals}>/approvals</button>
        <button onClick={() => setTab("traces")}>/traces</button>
      </div>
      {error && <pre style={{ background: "#fee", padding: 10 }}>{error}</pre>}

      {tab === "chat" && (
        <div>
          <button disabled={!token} onClick={startRun}>Run todo-html Migration (202 Accepted)</button>
          {runInfo && <pre>{JSON.stringify(runInfo, null, 2)}</pre>}
          <ul>
            {events.map((e, i) => (
              <li key={i}><strong>{e.step}</strong> [{e.agent_id}] → {e.verdict} ({e.reason_code})</li>
            ))}
          </ul>
        </div>
      )}
      {tab === "admin" && adminData && <pre>{JSON.stringify(adminData, null, 2)}</pre>}
      {tab === "approvals" && approvals.map((a) => (
        <div key={a.approval_id} style={{ border: "1px solid #ccc", padding: 10, marginBottom: 8 }}>
          <div><strong>{a.approval_id}</strong> — status: {a.status} — sha256: <code>{a.target_digest_sha256.slice(0, 16)}…</code></div>
          {a.status === "pending" && (
            <div style={{ marginTop: 6, display: "flex", gap: 8 }}>
              <button onClick={() => decide(a.approval_id, "approve")}>Approve (Revalidate)</button>
              <button onClick={() => decide(a.approval_id, "reject")}>Reject</button>
            </div>
          )}
        </div>
      ))}
      {tab === "traces" && <pre>{JSON.stringify(traces, null, 2)}</pre>}
    </div>
  );
}
