# ASES Architecture

This document describes the components, the orchestration model, the control
flow, and the defended design decisions of the Agentic Software Engineering
System (ASES).

---

## 1. Two layers

ASES has two clearly separated layers. Conflating them is the most common way to
misread the system.

```
┌─────────────────────────────────────────────────────────────────────┐
│  CONTROL PLANE  (the deliverable)                                     │
│  Orchestrator · DAG · Gates · Policy · Approvals · Retries/Rollback   │
│  Memory & Context Store · Audit/Trace Store · Reliability Metrics     │
│  API + Observability Dashboard                                        │
└───────────────────────────────┬─────────────────────────────────────┘
                                 │ invokes (context → result)
┌───────────────────────────────▼─────────────────────────────────────┐
│  WORK PLANE  (the agents)                                            │
│  Requirement · Planning · Architecture · CodeGen · TestGen ·         │
│  Documentation · Security · Release Readiness · Human Approval       │
└───────────────────────────────┬─────────────────────────────────────┘
                                 │ produces
┌───────────────────────────────▼─────────────────────────────────────┐
│  ARTIFACT  (the output)  →  a runnable, tested URL-shortener service  │
└─────────────────────────────────────────────────────────────────────┘
```

**Agents are pure functions** `AgentContext → AgentResult` with no knowledge of
the DAG, retries, gates, or approvals. **All governance lives in the engine.**
This separation is what makes agents unit-testable in isolation and the
orchestration reusable across workflows.

---

## 2. Components

| Component | Module | Responsibility |
|---|---|---|
| **Orchestrator engine** | `ases/orchestrator/engine.py` | Stateful executor: scheduling, gates, policy, approvals, retries, rollback, safe-stop, re-plan, persistence. |
| **Dependency DAG** | `ases/orchestrator/dag.py` | Declarative workflow: nodes + edges + per-node governance metadata; validation & cycle detection. |
| **Policy engine** | `ases/orchestrator/policy.py` | Security / compliance / change-control guardrails around every node. |
| **Memory & context store** | `ases/memory/store.py` | Cross-stage blackboard + append-only decision lineage. |
| **Audit / trace store** | `ases/audit/store.py` | Immutable, ordered event log persisted as JSONL. |
| **Reliability metrics** | `ases/metrics/reliability.py` | Success rate, retry/rollback frequency, MTTR, latency — derived from the audit log. |
| **LLM provider** | `ases/llm/provider.py` | Pluggable agent reasoning: deterministic (default) or Claude. |
| **Agents** | `ases/agents/*.py` | The ten SDLC specialists. |
| **Workflow** | `ases/workflows/sdlc.py` | The concrete SDLC DAG wiring. |
| **API + dashboard** | `ases/api/` | HTTP control plane and live observability UI. |
| **Scenarios** | `scenarios/` | Greenfield / brownfield / ambiguous inputs. |

---

## 3. The SDLC workflow (dependency graph)

```mermaid
flowchart LR
  R[requirements] --> P[planning] --> A[architecture] --> AD{{approve_design}}
  AD --> C[codegen]
  C --> T[testgen]
  C --> D[documentation]
  C --> S[security]
  T --> RR[release_readiness]
  D --> RR
  S --> RR
  RR --> AR{{approve_release}}
  S -. dynamic re-plan .-> C
```

- `approve_design` and `approve_release` (`{{ }}`) are **human-approval
  checkpoints** — first-class DAG nodes.
- `testgen`, `documentation`, `security` form a **parallel wave** (all depend on
  `codegen`) that **synchronizes** at `release_readiness`.
- The dotted edge is a **dynamic re-plan**: the security agent can invalidate
  `codegen` (and everything downstream) and force a re-run — this is *not* a
  static edge; it is issued at runtime and bounded by a re-plan budget.

This is a **non-linear, stateful** graph, not a task chain: nodes progress by
dependency satisfaction, run in parallel where independent, pause for humans, and
can be re-entered by a re-plan.

---

## 4. Control flow (per run)

```
RUN_STARTED
  loop until no progress or halt/pause:
    propagate skips        # unreachable-after-failure nodes → SKIPPED
    compute runnable wave   # PENDING nodes whose deps all SUCCEEDED
    for each node in wave:
        NODE_STARTED
        entry gate          → GATE_BLOCKED? → fail
        policy pre-check     → change-control / autonomy → POLICY_BLOCK? → fail
        approval node?       → auto-grant (unattended) or PAUSE (awaiting_approval)
        run agent (retries)  → NODE_RETRY* on failure within budget
            success:
              exit gate      → GATE_BLOCKED? → retry / fail
              policy post     → secret/unsafe scan → POLICY_BLOCK? → fail
              → NODE_SUCCEEDED, persist outputs + decision lineage
              → apply re-plan if requested (bounded)
            terminal failure:
              per-node ROLLBACK
              NODE_FAILED
              critical? → SAFE-STOP (skip remainder) → RUN_HALTED
finalize → RUN_COMPLETED, write report.json
```

Every capitalized token is an **audit event**. The reliability metrics and the
dashboard are computed *from* these events.

### Node state machine

```
PENDING → READY → RUNNING → SUCCEEDED
                     │  ├────────────→ WAITING_APPROVAL → (decision) → PENDING…
                     │  └────────────→ FAILED → (rollback)
   (upstream failed) └→ SKIPPED
        (re-plan resets any terminal node) → PENDING
```

---

## 5. Governance mechanics

**Entry/exit gates** — per-node pre/postconditions (`workflows/sdlc.py`). E.g.
`codegen`'s exit gate asserts the entrypoint file exists on disk; `security`'s
blocks on any critical finding; `release_readiness`'s requires a GO.

**Policy guardrails** (`orchestrator/policy.py`) — platform-level backstop that
runs *around* every node:
- *pre*: change control (a `high_impact` node requires a granted governing
  approval) and autonomy boundary (an agent may never self-approve).
- *post*: security scan of produced artifacts (hardcoded secrets → hard block;
  unsafe constructs like `eval`/`shell=True` → warning).

**Human approval** (`agents/human_approval.py`) — a checkpoint node returns
`waiting` until a decision is recorded. In unattended mode the engine
auto-grants (still audited); interactively the run **pauses** (`awaiting_approval`)
until `submit_approval()` is called (CLI prompt or dashboard button), then
`resume()` re-runs the node with the decision. `approved` → proceed;
`rejected` → node fails → safe-stop.

**Bounded retries** — `max_retries` per node; transient failures emit
`NODE_RETRY` and re-run; exhaustion is terminal. Recovery time feeds MTTR.

**Rollback & safe-stop** — a terminal node failure triggers that node's rollback
handler (e.g. `codegen` deletes its generated files), then, if the node is
`critical`, a **safe-stop**: scheduling halts and the remainder is `SKIPPED`.
Prior successes are preserved as checkpoints (see decision #4).

**Dynamic re-plan** — an agent returns `replan=[node_ids]`; the engine resets
those nodes *and their transitive dependents* to `PENDING`, increments a per-node
re-plan counter, and re-executes them. A global `max_replans` budget prevents
loops (`REPLAN_SUPPRESSED` once exhausted). Demonstrated by the security→codegen
hardening loop in the brownfield scenario.

**Context & decision lineage** — successful node outputs are written to the
memory blackboard (so downstream agents reason over structured upstream outputs,
not raw prose), and every decision is appended to an ordered lineage with its
rationale and the decisions it builds on.

---

## 6. Reliability metrics

All derived from the audit log (`metrics/reliability.py`):

- **success rate** — terminal `SUCCEEDED / (SUCCEEDED + FAILED)`.
- **retry / rollback frequency** — normalized per node.
- **MTTR** — mean time from a node's first disruption (retry or failure) to its
  eventual success. So both retry-recovered and re-plan-recovered nodes count.
- **end-to-end latency** — `RUN_STARTED → RUN_COMPLETED/HALTED`.
- **per-node latency**, **replans**, **approval outcomes**, **gate/policy blocks**.

---

## 7. Key design decisions (defended)

1. **Deterministic-by-default agents; optional Claude brain.** The orchestration
   layer is the differentiator and is fully real regardless of provider. A
   deterministic default guarantees a reproducible, dependency-free, offline
   prototype; the pluggable `LLMProvider` upgrades reasoning when configured and
   *always* falls back on failure. Trade-off: templated outputs are less varied
   than LLM output but are correct, tested, and reproducible.
2. **Control/work-plane split.** Agents don't know about governance; the engine
   owns it. Buys isolation-testability and workflow reuse; costs a little
   indirection (agents communicate only via `outputs`/`replan`/gates).
3. **Metrics and dashboard are read *from* the audit log.** Single source of
   truth; nothing shown that isn't traceable. Costs a recompute per report
   (cheap at this scale).
4. **Safe-stop preserves prior checkpoints instead of cascade-rollback.** A
   human can inspect exactly how far the pipeline got and why it stopped;
   per-node rollback still cleans the failed node. Trade-off: a full transactional
   rollback would guarantee an all-or-nothing workspace but destroy diagnostic
   state; cascade rollback is available behind a flag if desired.
5. **Approval checkpoints are DAG nodes, not side-channels.** They schedule,
   gate, audit, and re-plan exactly like any other node, which keeps the model
   uniform and the autonomy boundary enforceable by policy.

---

## 8. Extending the platform

- **New agent** → subclass `Agent`, return an `AgentResult`; wire a `Node` into a
  workflow with its gates/retries/rollback.
- **New workflow** → build a `DAG` of nodes; the engine is workflow-agnostic.
- **Real storage / LLM** → implement the `Store` interface in the generated
  service, or set `ASES_LLM=on` for Claude-backed agents.
- **Durable runs** → the run directory (`runs/<id>/`) already persists state,
  audit, memory, and report; swap the in-process registry for a queue to survive
  restarts.
