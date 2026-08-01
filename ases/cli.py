"""Command-line entrypoint for the ASES platform.

    python -m ases.cli run greenfield
    python -m ases.cli run brownfield
    python -m ases.cli run ambiguous
    python -m ases.cli list
    python -m ases.cli serve            # start the observability dashboard/API
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict

# Ensure the repo root is importable so `scenarios` resolves when run in-tree.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ases.config import settings  # noqa: E402
from ases.orchestrator.engine import Orchestrator  # noqa: E402
from ases.workflows.sdlc import build_sdlc_dag  # noqa: E402
from scenarios import SCENARIOS, get_scenario  # noqa: E402

_STATUS_ICON = {
    "succeeded": "[ok]",
    "failed": "[FAIL]",
    "skipped": "[skip]",
    "rolled_back": "[rollback]",
    "waiting_approval": "[wait]",
    "pending": "[..]",
    "running": "[run]",
    "ready": "[rdy]",
}


def _run(args: argparse.Namespace) -> int:
    spec = get_scenario(args.scenario)
    if args.no_auto_approve:
        settings.auto_approve = False

    dag = build_sdlc_dag(max_retries=settings.default_max_retries)
    print(f"\n=== ASES pipeline — scenario: {spec['scenario']} ===")
    print(f"Requirement: {spec['requirement']}\n")
    print(f"DAG '{dag.name}': {len(dag)} nodes, "
          f"order: {' → '.join(dag.topological_order())}\n")

    orch = Orchestrator(
        dag, spec["requirement"], spec["scenario"], inputs=spec.get("inputs", {})
    )
    state = orch.run()

    # If paused for a manual approval, honor it interactively (only when
    # auto-approve is off).
    while state.status == "awaiting_approval":
        node_id = state.awaiting or ""
        res = orch.state.node_results.get(node_id, {})
        prompt = orch.dag.nodes[node_id].agent.prompt  # type: ignore[attr-defined]
        print(f"\n⏸  APPROVAL REQUIRED @ {node_id}: {prompt}")
        answer = input("    approve? [y/N]: ").strip().lower()
        orch.submit_approval(node_id, "approved" if answer == "y" else "rejected")
        state = orch.resume()

    _print_trace(orch)
    _print_report(orch)
    return 0 if state.status == "completed" else 1


def _print_trace(orch: Orchestrator) -> None:
    print("\n--- Execution trace (node status) ---")
    for nid in orch.dag.topological_order():
        node = orch.dag.nodes[nid]
        status = orch.state.node_status[nid]
        icon = _STATUS_ICON.get(status, "?")
        attempts = orch.state.node_attempts.get(nid, 0)
        replans = orch.state.node_replans.get(nid, 0)
        extra = []
        if attempts > 1:
            extra.append(f"{attempts} attempts")
        if replans:
            extra.append(f"{replans} replan(s)")
        tail = f"  [{', '.join(extra)}]" if extra else ""
        print(f"  {icon} {nid:<18} {status:<16} ({node.phase}){tail}")


def _print_report(orch: Orchestrator) -> None:
    report = orch.report()
    m = report["metrics"]
    print(f"\n--- Run: {report['run_id']}  status: {report['status'].upper()} "
          f"(provider: {report['provider']}) ---")
    print("\nReliability metrics:")
    print(f"  success rate     : {m['success_rate']*100:.0f}%  "
          f"({m['succeeded']}/{m['succeeded']+m['failed']} nodes)")
    print(f"  retries          : {m['retries']}  (freq {m['retry_frequency']:.2f})")
    print(f"  rollbacks        : {m['rollbacks']}  compensations: {m['compensations']}  "
          f"replans: {m['replans']}")
    print(f"  approvals        : {m['approvals_granted']} granted / "
          f"{m['approvals_rejected']} rejected")
    print(f"  gate/policy blocks: {m['gate_blocks']} / {m['policy_blocks']}")
    print(f"  MTTR             : {m['mttr_s']*1000:.1f} ms")
    print(f"  end-to-end       : {m['end_to_end_latency_s']*1000:.1f} ms")

    if report["open_questions"]:
        print("\nOpen questions (surfaced to human review):")
        for q in report["open_questions"]:
            print(f"  ? {q}")
    if report["assumptions"]:
        print("\nAssumptions:")
        for a in report["assumptions"][:6]:
            print(f"  - {a}")
    if report["risks"]:
        print("\nRisks / trade-offs:")
        for r in report["risks"][:8]:
            print(f"  ! {r}")

    print("\nDecision lineage:")
    for d in report["decision_lineage"]:
        print(f"  [{d['node_id']}] {d['summary']}")

    print(f"\nArtifacts ({len(report['artifacts'])}) under {report['workspace']}:")
    for a in report["artifacts"]:
        print(f"  · {a}")

    print(f"\nFull report: runs/{report['run_id']}/report.json")
    print(f"Audit trail : runs/{report['run_id']}/audit.jsonl "
          f"({len(report['audit_events'])} events)\n")


def _list(_: argparse.Namespace) -> int:
    print("Available scenarios:")
    for name, fn in SCENARIOS.items():
        spec = fn()
        print(f"  {name:<12} — {spec['requirement'][:80]}")
    return 0


def _serve(args: argparse.Namespace) -> int:
    try:
        import uvicorn
    except ImportError:
        print("uvicorn is required to serve the dashboard: pip install 'uvicorn[standard]'")
        return 1
    print(f"ASES observability dashboard → http://{args.host}:{args.port}")
    uvicorn.run("ases.api.server:app", host=args.host, port=args.port, reload=False)
    return 0


def main(argv: Any = None) -> int:
    parser = argparse.ArgumentParser(prog="ases", description="Agentic Software Engineering System")
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="run a scenario end-to-end")
    p_run.add_argument("scenario", choices=list(SCENARIOS), nargs="?", default="greenfield")
    p_run.add_argument("--no-auto-approve", action="store_true",
                       help="pause for interactive human approval at checkpoints")
    p_run.set_defaults(func=_run)

    p_list = sub.add_parser("list", help="list available scenarios")
    p_list.set_defaults(func=_list)

    p_serve = sub.add_parser("serve", help="serve the observability dashboard + API")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8080)
    p_serve.set_defaults(func=_serve)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        # Default: run greenfield.
        args.scenario = "greenfield"
        args.no_auto_approve = False
        return _run(args)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
