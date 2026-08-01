"""Governance controls: retries/MTTR, rollback, safe-stop, replan, approvals."""
from ases.orchestrator.dag import DAG, Node
from ases.orchestrator.engine import Orchestrator
from tests.stubs import FailAgent, FlakyAgent, OkAgent, ReplanAgent, RollbackTracker


def _orch(dag, tmp_settings, **kw):
    return Orchestrator(dag, "req", "test", settings=tmp_settings, **kw)


def test_bounded_retry_recovers_and_records_mttr(tmp_settings):
    dag = DAG()
    dag.add(Node(id="flaky", name="flaky", agent=FlakyAgent("flaky", fail_times=1),
                 depends_on=[], max_retries=2))
    orch = _orch(dag, tmp_settings)
    state = orch.run()
    assert state.status == "completed"
    assert state.node_status["flaky"] == "succeeded"
    assert state.node_attempts["flaky"] == 2  # failed once, succeeded on retry
    m = orch.metrics()
    assert m.retries == 1
    assert m.mttr_s >= 0.0  # recovery time was measured


def test_retry_budget_exhaustion_fails_and_halts(tmp_settings):
    dag = DAG()
    dag.add(Node(id="broken", name="broken", agent=FailAgent("broken"),
                 depends_on=[], max_retries=2, critical=True))
    dag.add(Node(id="after", name="after", agent=OkAgent("after"), depends_on=["broken"]))
    orch = _orch(dag, tmp_settings)
    state = orch.run()
    assert state.status == "halted"
    assert state.node_status["broken"] == "failed"
    assert state.node_status["after"] == "skipped"  # safe-stop skipped remainder
    assert orch.state.node_attempts["broken"] == 3   # max_retries + 1


def test_rollback_runs_on_failure(tmp_settings):
    tracker = RollbackTracker()
    dag = DAG()
    dag.add(Node(id="broken", name="broken", agent=FailAgent("broken"),
                 depends_on=[], max_retries=0, rollback=tracker.handler("broken")))
    orch = _orch(dag, tmp_settings)
    orch.run()
    assert tracker.calls == ["broken"]  # per-node rollback fired


def test_saga_compensation_on_downstream_failure(tmp_settings):
    # A side-effecting node commits work, then a LATER critical node fails.
    # The saga must compensate the committed node (reverse-topo) on safe-stop.
    tracker = RollbackTracker()
    dag = DAG()
    dag.add(Node(id="build", name="build", agent=OkAgent("build"),
                 side_effecting=True, compensate=tracker.handler("build")))
    dag.add(Node(id="verify", name="verify", agent=FailAgent("verify"),
                 depends_on=["build"], max_retries=0, critical=True))
    orch = _orch(dag, tmp_settings)
    state = orch.run()
    assert state.status == "halted"
    assert state.node_status["build"] == "compensated"   # committed work undone
    assert state.node_status["verify"] == "failed"
    assert tracker.calls == ["build"]                    # compensate handler ran
    assert orch.metrics().compensations == 1


def test_parallel_wave_runs_independent_nodes(tmp_settings):
    # Three independent nodes off one root should execute as one parallel wave.
    dag = DAG()
    dag.add(Node(id="root", name="root", agent=OkAgent("root")))
    for n in ("a", "b", "c"):
        dag.add(Node(id=n, name=n, agent=OkAgent(n), depends_on=["root"]))
    orch = _orch(dag, tmp_settings)
    state = orch.run()
    assert state.status == "completed"
    assert all(state.node_status[n] == "succeeded" for n in ("a", "b", "c"))
    assert any(e.event_type == "PARALLEL_WAVE" for e in orch.audit.events)


def test_dynamic_replan_reruns_downstream(tmp_settings):
    dag = DAG()
    dag.add(Node(id="target", name="target", agent=OkAgent("target"), depends_on=[]))
    # 'source' depends on target and asks target to re-run once.
    dag.add(Node(id="source", name="source", agent=ReplanAgent("source", "target"),
                 depends_on=["target"]))
    orch = _orch(dag, tmp_settings)
    state = orch.run()
    assert state.status == "completed"
    # target re-ran (replan count incremented), source re-ran as a dependent.
    assert state.node_replans["target"] == 1
    assert state.node_replans["source"] == 1
    assert orch.metrics().replans == 1


def test_replan_is_bounded(tmp_settings):
    # A source that always replans must be capped by max_replans, not loop forever.
    settings = tmp_settings
    settings.max_replans = 2

    from ases.agents.base import Agent, AgentResult

    class AlwaysReplan(Agent):
        name = "loop"

        def run(self, ctx):
            return AgentResult(status="success", replan=["target"])

    dag = DAG()
    dag.add(Node(id="target", name="target", agent=OkAgent("target")))
    dag.add(Node(id="loop", name="loop", agent=AlwaysReplan(), depends_on=["target"]))
    orch = _orch(dag, settings)
    state = orch.run()
    assert state.status == "completed"
    assert orch.metrics().replans <= settings.max_replans


def test_human_rejection_triggers_safe_stop(tmp_settings):
    from ases.agents.human_approval import HumanApprovalAgent

    settings = tmp_settings
    settings.auto_approve = False  # force a manual decision

    dag = DAG()
    dag.add(Node(id="design", name="design", agent=OkAgent("design")))
    dag.add(Node(id="gate", name="gate",
                 agent=HumanApprovalAgent("gate", "approve?"),
                 depends_on=["design"], critical=True))
    dag.add(Node(id="build", name="build", agent=OkAgent("build"), depends_on=["gate"]))

    orch = _orch(dag, settings)
    state = orch.run()
    assert state.status == "awaiting_approval"
    assert state.awaiting == "gate"

    orch.submit_approval("gate", "rejected", by="human", note="not ready")
    state = orch.resume()
    assert state.status == "halted"
    assert state.node_status["gate"] == "failed"
    assert state.node_status["build"] == "skipped"
    assert orch.metrics().approvals_rejected == 1


def test_manual_approval_then_completes(tmp_settings):
    from ases.agents.human_approval import HumanApprovalAgent

    settings = tmp_settings
    settings.auto_approve = False

    dag = DAG()
    dag.add(Node(id="gate", name="gate", agent=HumanApprovalAgent("gate", "approve?")))
    dag.add(Node(id="build", name="build", agent=OkAgent("build"), depends_on=["gate"]))

    orch = _orch(dag, settings)
    orch.run()
    orch.submit_approval("gate", "approved")
    state = orch.resume()
    assert state.status == "completed"
    assert state.node_status["build"] == "succeeded"
    assert orch.metrics().approvals_granted == 1
