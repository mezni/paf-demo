# Agent Harness
### Industrializing Multi-Agent Execution Without Surrendering Control

Decoupled Control Plane · Zero-Trust Data Plane · Anti-TOCTOU HITL · Real-Cost FinOps

<span class="lead">POC Client Demo — <code>todo-html</code> → <code>main.py</code> + <code>templates/index.html</code></span>

<!--
Speaker notes:
Welcome everyone. Model orchestration shifts every quarter, so our thesis is simple:
don't bet enterprise trust on prompts or a single agent framework. Lock governance,
multi-tenant isolation, approval integrity, and real-cost accounting inside the harness.
-->

---

## The Problem We Are Solving

* **Prompt-embedded controls fail audits:** Permissions and safety rules inside system prompts are bypassable.
* **Fragile synchronous loops:** Long runs drop state on timeouts, retries, or browser disconnects.
* **Approval drift (TOCTOU):** Approving a UI summary does not guarantee the exported artifact matches.
* **Incomplete FinOps:** Token-only billing hides retries, worker CPU, storage, and connector costs.

**POC Anchor Scenario:** Migrating `todo-html` into `main.py` + `templates/index.html` with `dev-agent` (`rw_sandbox`) and `qa-agent` (`read_only`).

<!--
Speaker notes:
Most agent pilots stall not because models can't code, but because CISOs, CIOs, and FinOps
cannot verify what ran, under which identity, against which unmutated artifact, or at what true cost.
-->

---

## Architectural Split: Control Plane vs. Data Plane

```mermaid
flowchart LR
    subgraph CP["Control Plane"]
        AUTH["OIDC / Demo JWT\nServer-Derived Tenant"]
        PAP["PAP / PDP / PEP\nRBAC · ABAC · Quotas"]
        API["FastAPI\n202 Accepted · SSE · HITL"]
    end
    subgraph BUS["Async Backbone"]
        RMQ["RabbitMQ\nDurable Queue + ACK"]
        RDS["Redis\nLocks · Idempotency"]
    end
    subgraph DP["Data Plane"]
        WRK["Python Worker\nFrozen Snapshot"]
        DEV["dev-agent\nrw_sandbox"]
        QA["qa-agent\nread_only"]
    end
    AUTH --> API --> PAP --> RMQ --> WRK
    WRK <--> RDS
    WRK --> DEV
    WRK --> QA
harness-core has zero framework imports (LangGraph today; Microsoft Agent Framework adapter-ready).
Live Demo Arc (5 Proof Points, ~7 Minutes)
Act	Live Action	Security / Ops Proof	Expected Result
1. RBAC & Isolation	Alice (equipe-a) hits /admin; Bob (equipe-b) isolated	Server-derived tenant_id, Default Deny	403 for non-admins; zero leakage
2. Async & Snapshot	Launch todo-html + Idempotency-Key; SSE reconnect	Decoupled execution, frozen engine_version	202 Accepted, run_id, correlation_id
3. Guardrails	qa-agent runs AST/XSS + simulated write	Enforcement outside LLM prompt	DENY (TOOL_READ_ONLY_VIOLATION)
4. Anti-TOCTOU HITL	Pause at waiting_hitl; tamper main.py; restore & approve	SHA-256 + TTL revalidated at export	409 DIGEST_MISMATCH_ANTI_TOCTOU, then consumed
5. Audit & FinOps	Filter /traces by correlation_id	3D observability (no raw CoT) + ledger	Verdicts, worker_ms, pending_reconciliation
Self-Modification & Promotion Boundaries
Zero agent self-governance: Agents cannot edit policies, raise max_hops, approve their own approval_id, or rewrite active run snapshots.
Controlled promotion loop:
Versioned candidate (agent / workflow / adapter)
10-dimension evaluation (accuracy, contracts, attack resistance, cost per successful run)
Human gate (HITL) → canary / rollback on new runs only
True FinOps: Beyond Token Pricing
Full cost taxonomy: Input/output/cached tokens, model rates, tool/MCP & connector calls, runs & retries, worker runtime, storage, vector search, infrastructure.
In-flight enforcement: Pre-step budget leases and hard stops during execution—not post-mortem surprises.
Dual ledger: estimated_cost_usd for live gating paired with reconciled_cost_usd (pending_reconciliation in POC) for variance audits.
Phased Rollout: POC → V1 → Kubernetes
Stage	Topology	Key Additions
POC (Today)	Docker Compose, demo JWTs, local mount, pytest + CI	Proves all 5 acceptance criteria with minimal footprint
V1 (Hardened)	Enterprise OIDC, Postgres RLS, S3/MinIO, Credential Broker, FinOps hard-stops, scans & backups	Operable multi-tenant socle without K8s tax
Scale (K8s)	Dedicated worker pools, HA DB/Broker, hardened sandboxes, multi-AZ	Triggered only when concurrency, SLAs, or isolation require it
Closing & Decision Ask
POC Sign-Off: Green tests/test_poc_acceptance.py CI run + 5-act walkthrough
V1 Decisions Needed: Target OIDC IdP · S3/object storage · Initial tenant budget caps
### Render locally (Marp CLI)
```bash
npx @marp-team/marp-cli@latest slides.md --html --output agent-harness-demo.html
# Or export PDF with presenter notes preserved in source:
npx @marp-team/marp-cli@latest slides.md --allow-local-files --pdf --output agent-harness-demo.pdf

(Note: depending on your Marp renderer, Mermaid blocks may need a Mermaid plugin or pre-rendered SVGs if your viewer does not execute Mermaid natively.)




flowchart TB
    subgraph Clients["Client Layer"]
        UI["React + TS + Vite UI\n(/chat · /admin · /approvals · /traces)"]
    end

    subgraph CP["Control Plane (FastAPI · Governance)"]
        AUTH["OIDC / Demo JWT\nServer-Derived tenant_id"]
        PAP["PAP / PDP / PEP\n4 Identities · Default Deny · Quotas"]
        HITL["HITL Gate\nSHA-256 Revalidation · TTL"]
        TR_API["Traces & FinOps API\ncorrelation_id · No Raw CoT"]
    end

    subgraph Backbone["Async & State Backbone"]
        RMQ["RabbitMQ\nDurable Queue + ACK + DLQ"]
        RDS["Redis\nLocks · Idempotency · Streams"]
        PG[("PostgreSQL\nSnapshots · Checkpoints · Ledger")]
        S3[("S3 / Workspaces\n/workspaces/tenant/session/")]
    end

    subgraph DP["Data Plane (Isolated Execution)"]
        WRK["Python Worker\nFrozen RunSnapshot"]
        DEV["dev-agent\nrw_sandbox · LangGraph"]
        QA["qa-agent\nread_only · AST/XSS"]
        MCP["Integration / MCP Broker\nScoped Leases · Rate Limits"]
    end

    subgraph ObsFin["Observability & FinOps"]
        OTEL["OpenTelemetry Collector\nTracing · Audit · Redaction"]
        FIN["FinOps Ledger\nestimated vs. reconciled"]
    end

    UI -->|"REST + Idempotency-Key"| AUTH
    UI <-->|"SSE + Last-Event-ID"| TR_API
    AUTH --> PAP
    PAP -->|"202 Accepted"| RMQ
    HITL -->|"Verify digest & TTL"| S3
    HITL --> RDS

    RMQ --> WRK
    WRK <--> RDS
    WRK <--> PG
    WRK --> DEV --> S3
    WRK --> QA -.->|"DENY write"| S3
    WRK --> MCP

    WRK --> OTEL
    PAP --> OTEL
    WRK --> FIN
    FIN <--> PG







classDiagram
    direction LR

    class RunStatus {
        <<enumeration>>
        QUEUED
        RUNNING
        WAITING_HITL
        COMPLETED
        FAILED
        BLOCKED
    }

    class AgentMode {
        <<enumeration>>
        READ_ONLY
        RW_SANDBOX
    }

    class PolicyVerdict {
        <<enumeration>>
        ALLOW
        DENY
        REQUIRE_HITL
        INFO
    }

    class IdentityContext {
        +str user_id
        +str tenant_id
        +str role
        +verify_token(token, secret)$ IdentityContext
        +resolve_workspace_path(root, tenant_id, session_id, rel_path)$ Path
    }

    class RunSnapshot {
        +str run_id
        +str correlation_id
        +str tenant_id
        +str session_id
        +str workflow_id
        +str engine_version
        +dict~str,str~ agent_versions
        +int max_hops
        +RunStatus status
        +datetime created_at
    }

    class PolicyDecision {
        +bool allowed
        +PolicyVerdict verdict
        +str reason_code
        +evaluate_policy(role, agent_id, mode, action, hop_count, max_hops)$ PolicyDecision
    }

    class ExecutionAdapter {
        <<interface>>
        +manifest() dict
        +invoke(snapshot, workspace_path, prompt) dict
    }

    class LangGraphAdapter {
        +str engine_version
        +invoke(snapshot, workspace_path, prompt) dict
    }

    class NativeAstAdapter {
        +str engine_version
        +invoke(snapshot, workspace_path, prompt) dict
    }

    class ApprovalRequest {
        +str approval_id
        +str run_id
        +str correlation_id
        +str tenant_id
        +str action
        +str target_path
        +str target_digest_sha256
        +datetime expires_at
        +str status
        +revalidate_digest(actual_sha256, now) bool
    }

    class TraceEvent {
        +int seq
        +str run_id
        +str correlation_id
        +str tenant_id
        +str actor_user
        +str agent_id
        +str runtime_id
        +str connector_id
        +str step
        +PolicyVerdict verdict
        +str reason_code
        +dict payload
        +datetime timestamp
    }

    class CostEntry {
        +str run_id
        +str correlation_id
        +str tenant_id
        +str agent_id
        +int input_tokens
        +int output_tokens
        +int worker_ms
        +float estimated_cost_usd
        +float reconciled_cost_usd
        +str reconciliation_status
    }

    IdentityContext "1" --> "*" RunSnapshot : authorizes (server-derived)
    RunSnapshot --> RunStatus : tracks
    RunSnapshot "1" --> "*" TraceEvent : correlates
    RunSnapshot "1" --> "*" ApprovalRequest : pauses for
    RunSnapshot "1" --> "*" CostEntry : accounts
    ExecutionAdapter <|.. LangGraphAdapter : implements (rw_sandbox)
    ExecutionAdapter <|.. NativeAstAdapter : implements (read_only)
    ExecutionAdapter ..> AgentMode : constrained by
    PolicyDecision --> PolicyVerdict : emits
    ApprovalRequest ..> RunSnapshot : resumes / blocks





flowchart TB
    subgraph Apps["apps/"]
        WEB["web\n(React · TS · Vite)"]
    end

    subgraph Services["services/"]
        CP["control-plane\n(FastAPI · Auth · HITL · Traces)"]
        WRK["worker\n(Consumer RMQ · Checkpoints · FinOps)"]
        subgraph Agents["agents/"]
            DEV["dev-agent\n(rw_sandbox · LangGraph)"]
            QA["qa-agent\n(read_only · AST/XSS)"]
        end
        subgraph V1Svc["V1 hardening (planned)"]
            CB["credential-broker\n(Leases · Vault)"]
            MCP["mcp-broker\n(Allowlist · Rate Limit)"]
        end
    end

    subgraph Packages["packages/"]
        CORE["harness-core\n(contracts · policies · security · db)"]
        ADAPT["harness-adapters\n(ExecutionAdapter ports)"]
    end

    subgraph Infra["External / State Boundaries"]
        PG[("PostgreSQL\n(Runs · RLS · Ledger)")]
        RDS[("Redis\n(Locks · Idempotency)")]
        RMQ[("RabbitMQ\n(Durable Queue · DLQ)")]
        WS[("/workspaces\n(DEV: rw · QA: ro)")]
        OTEL["OTel Collector\n(Redaction · No Raw CoT)"]
    end

    WEB -->|"HTTPS / JWT / SSE"| CP
    CP --> CORE
    WRK --> CORE
    WRK --> ADAPT
    DEV --> CORE
    QA --> CORE
    ADAPT -.->|"implements"| DEV
    ADAPT -.->|"implements"| QA

    CP --> PG
    CP --> RDS
    CP --> RMQ
    WRK --> PG
    WRK --> RDS
    WRK --> RMQ
    WRK --> DEV
    WRK --> QA
    DEV -->|"rw"| WS
    QA -.->|"ro (DENY write)"| WS
    CP -->|"verify SHA-256"| WS

    WRK -.-> CB
    WRK -.-> MCP
    CB -.-> MCP
    CP -.-> OTEL
    WRK -.-> OTEL

