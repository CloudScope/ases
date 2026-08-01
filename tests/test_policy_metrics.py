"""Policy guardrails and reliability metrics."""
from pathlib import Path

from ases.agents.base import AgentContext, AgentResult
from ases.audit.store import AuditStore
from ases.llm.provider import DeterministicProvider
from ases.memory.store import MemoryStore
from ases.metrics.reliability import ReliabilityMetrics
from ases.orchestrator.dag import Node
from ases.orchestrator.policy import PolicyEngine, secret_scan
from tests.stubs import OkAgent


def _ctx(tmp_path):
    ws = Path(tmp_path) / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    return AgentContext(
        run_id="t", requirement="r", scenario="test", inputs={}, upstream={},
        memory=MemoryStore("t"), audit=AuditStore("t"), workspace=ws,
        llm=DeterministicProvider(), approvals={}, node_id="n",
    )


def test_policy_blocks_hardcoded_secret(tmp_path):
    ctx = _ctx(tmp_path)
    (ctx.workspace / "leak.py").write_text('API_KEY = "sk-abcdefghijklmnopqrstuvwxyz123456"\n')
    node = Node(id="n", name="n", agent=OkAgent("n"))
    result = AgentResult(status="success", artifacts=["leak.py"])
    decision = PolicyEngine().check_post(node, ctx, result)
    assert not decision.allowed
    assert any("secret" in v for v in decision.violations)


def test_policy_warns_on_unsafe_construct(tmp_path):
    ctx = _ctx(tmp_path)
    (ctx.workspace / "danger.py").write_text("def f(x):\n    return eval(x)\n")
    node = Node(id="n", name="n", agent=OkAgent("n"))
    result = AgentResult(status="success", artifacts=["danger.py"])
    decision = PolicyEngine().check_post(node, ctx, result)
    assert decision.allowed  # warning, not a hard block
    assert any("eval" in w for w in decision.warnings)


def test_secret_scan_finds_private_key(tmp_path):
    d = Path(tmp_path)
    (d / "id_rsa.txt").write_text("-----BEGIN RSA PRIVATE KEY-----\nabc\n")
    findings = secret_scan(d)
    assert findings


def test_metrics_from_audit_counts_outcomes():
    audit = AuditStore("t")
    audit.record("RUN_STARTED")
    audit.record("NODE_STARTED", node_id="a")
    audit.record("NODE_RETRY", node_id="a", attempt=1)
    audit.record("NODE_SUCCEEDED", node_id="a")
    audit.record("NODE_STARTED", node_id="b")
    audit.record("NODE_FAILED", node_id="b")
    audit.record("RUN_HALTED")

    m = ReliabilityMetrics.from_audit(audit, node_count=2)
    assert m.succeeded == 1 and m.failed == 1
    assert m.retries == 1
    assert 0.0 <= m.success_rate <= 1.0
    assert m.mttr_s >= 0.0
    assert m.end_to_end_latency_s >= 0.0
