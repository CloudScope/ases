# ASES — Agentic Software Engineering System

> Build an agentic execution model that transforms a requirement into a
> **reviewable engineering outcome** across the full SDLC — with controlled
> autonomy and audit-grade governance. Demonstration target: a **URL shortener**.

ASES is a production-style **multi-agent orchestration platform**, not a chatbot.
Ten specialist agents execute the SDLC under an explicit, stateful orchestration
layer that enforces dependency ordering, quality gates, policy guardrails, human
approvals, bounded retries, rollback, safe-stop, and dynamic re-planning — and
records an immutable audit trail with reliability metrics for everything it does.

The **URL shortener is the artifact the platform produces**; the platform itself
is the deliverable.

---

## Quickstart (zero dependencies to orchestrate)

The orchestration platform runs on the **Python standard library only** — no
API key, no network, no third-party packages. Agents are deterministic by
default (see [Design decisions](#key-design-decisions)).

```bash
git clone <this repo> && cd ases
python -m ases.cli run greenfield      # run the full SDLC pipeline
python -m ases.cli run brownfield      # enhancement + dynamic re-plan
python -m ases.cli run ambiguous       # under-specified requirement
python -m ases.cli list                # list scenarios
```

Each run prints the DAG, a per-node execution trace, reliability metrics, the
decision lineage, risks/assumptions/open-questions, and the paths to the
generated artifacts. Full machine-readable output lands in
`runs/<run_id>/report.json` and the audit trail in `runs/<run_id>/audit.jsonl`.

### Observability dashboard (needs FastAPI)

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m ases.cli serve               # http://127.0.0.1:8080
```

Launch runs, watch node status, metrics, decision lineage, and the audit trail
update live, and click **Approve / Reject** at human checkpoints.

### Run the generated service and its tests

Every run writes a real, runnable FastAPI URL shortener plus its own test suite:

```bash
. .venv/bin/activate
LATEST=$(ls -td runs/*/workspace | head -1)
cd "$LATEST"
python -m pytest url_shortener/tests -q     # 12 tests, all passing
python url_shortener/run.py                 # http://localhost:8000/docs
```

### Test the platform itself

```bash
. .venv/bin/activate && python -m pytest tests -q     # 30 tests
```

### Optional: LLM-augmented agents

```bash
export ASES_LLM=on            # requires: pip install anthropic + credentials
python -m ases.cli run greenfield
```

Orchestration is **identical** with or without the LLM — only the agents'
internal reasoning is upgraded. A missing key or a failed call transparently
falls back to the deterministic path, so a run never breaks.

---

## The three scenarios

| Scenario | Requirement | What it demonstrates |
|----------|-------------|----------------------|
| **greenfield** | Build a URL shortener from scratch (APIs, analytics, reliability). | Clean end-to-end decomposition → design → build → verify → release, two human approvals, 12 passing generated tests. |
| **brownfield** | Add analytics + rate limiting to the existing service and harden it. | **Codebase reasoning** (impacted-module analysis) and **dynamic re-plan**: the security agent finds a hardening gap and sends code generation back for rework, re-running six downstream nodes with the fix applied. |
| **ambiguous** | "Make it better and ready for scale. Fast and secure." | **Ambiguity handling**: the requirement agent detects vague terms, normalizes the problem, proceeds on explicit assumptions, and escalates open questions to the human approval checkpoint (controlled autonomy). |

---

## What each part maps to (requirements traceability)

| Assignment requirement | Where it lives |
|---|---|
| Requirement understanding & ambiguity | `ases/agents/requirement_analysis.py` |
| Task decomposition with dependencies | `ases/agents/planning.py`, `ases/workflows/sdlc.py` |
| Codebase reasoning (brownfield) | `ases/agents/architecture.py` (`_impact_analysis`) |
| **Workflow orchestration (differentiator)** | `ases/orchestrator/` (DAG, engine, policy) |
| Explicit dependency graph + entry/exit gates | `ases/orchestrator/dag.py`, `workflows/sdlc.py` |
| Sequential + parallel paths with sync | `verify` parallel wave → `release_readiness` join |
| Cross-stage context & decision lineage | `ases/memory/store.py` |
| Human approval checkpoints | `ases/agents/human_approval.py` |
| Bounded retries, fallback, rollback, safe-stop | `ases/orchestrator/engine.py` |
| Policy guardrails (security/compliance/change control) | `ases/orchestrator/policy.py` |
| Audit-grade observability & traceability | `ases/audit/store.py`, `ases/api/` dashboard |
| Reliability metrics (success/retry/rollback/MTTR/latency) | `ases/metrics/reliability.py` |
| Dynamic re-plan on upstream change | engine `_apply_replan` + security agent |
| Engineering output generation | `ases/agents/codegen.py`, `testgen.py`, `documentation.py` |
| Validation & risk control | `ases/agents/security.py`, gates + policy |
| Controlled autonomy | auto-run vs. human approval; agents can't self-approve |
| Final engineering summary | `report.json` / dashboard / CLI summary |

See **[ARCHITECTURE.md](ARCHITECTURE.md)** for the full component model, control
flow, and defended design decisions.

---

## Key design decisions

1. **Deterministic-by-default agents with an optional LLM brain.** The
   orchestration layer — the assignment's critical differentiator — is 100% real
   and identical either way. Making agents deterministic guarantees a
   runnable-everywhere prototype with reproducible governance behavior, while a
   pluggable `LLMProvider` lets Claude augment reasoning when configured. This is
   a deliberate reliability/reproducibility trade-off, documented as such.
2. **Control plane vs. work plane separation.** Agents are pure
   `context → result` functions with no knowledge of the DAG, retries, or gates.
   All governance lives in the engine. This keeps agents unit-testable in
   isolation and the orchestration reusable across workflows.
3. **Everything is traceable to an audit event.** Metrics and the dashboard are
   computed *from* the append-only audit log, never alongside it — so no number
   is shown that can't be traced to an event.
4. **Safe-stop preserves checkpoints.** On a critical failure the run halts and
   skips the remainder; prior successful stages are kept as inspectable
   checkpoints rather than cascade-rolled-back. Per-node rollback still undoes
   the failed node's partial work. (Trade-off discussed in ARCHITECTURE.md.)

---

## Testing approach

- **Platform tests** (`tests/`, 30 tests): DAG validation & cycle detection,
  bounded-retry recovery + MTTR, retry-budget exhaustion → safe-stop, per-node
  rollback, dynamic re-plan (and its bound), human approval + rejection paths,
  policy secret-blocking, metric derivation, and full end-to-end runs of all
  three scenarios with traceability assertions.
- **Generated-artifact tests** (`url_shortener/tests/`, 12 tests): integration
  tests over the real ASGI app (create/redirect/analytics/validation/collision/
  rate-limit/expiry) plus unit tests for the codec and store. These are authored
  by the Test Generation agent and *caught a real bug* in generated code during
  development (an empty store being silently discarded by `store or Store()`),
  which is exactly the point of the verification gate.

## Limitations & trade-offs

- In-memory storage and per-process rate-limit state (prototype scope);
  interfaces are swappable for Redis/SQL and shared limiter state.
- The engine executes a "ready wave" sequentially; independent nodes are safe to
  parallelize (marked with `parallel_group`) but run in-process for determinism.
- Deterministic agents produce templated (though genuinely correct and tested)
  code; the LLM path adds variability at the cost of reproducibility.
- Active-run approval state lives in the server process; a restart requires
  re-running (persisted reports remain readable). A durable queue would fix this.
