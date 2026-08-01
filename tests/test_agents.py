"""Each specialist agent produces the expected structured outputs."""
from pathlib import Path

from ases.agents.architecture import ArchitectureAgent
from ases.agents.base import AgentContext
from ases.agents.codegen import CodeGenerationAgent
from ases.agents.planning import PlanningAgent
from ases.agents.release_readiness import ReleaseReadinessAgent
from ases.agents.requirement_analysis import RequirementAnalysisAgent
from ases.agents.security import SecurityValidationAgent
from ases.agents.testgen import TestGenerationAgent
from ases.audit.store import AuditStore
from ases.llm.provider import DeterministicProvider
from ases.memory.store import MemoryStore


def make_ctx(tmp_path, requirement="Build a URL shortener", scenario="greenfield",
             upstream=None, inputs=None, node_id="n", iteration=0) -> AgentContext:
    ws = Path(tmp_path) / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    return AgentContext(
        run_id="t", requirement=requirement, scenario=scenario,
        inputs=inputs or {}, upstream=upstream or {},
        memory=MemoryStore("t"), audit=AuditStore("t"), workspace=ws,
        llm=DeterministicProvider(), approvals={}, node_id=node_id, iteration=iteration,
    )


def test_requirement_agent_flags_ambiguity(tmp_path):
    ctx = make_ctx(tmp_path, requirement="Make it better and ready for scale", scenario="ambiguous")
    res = RequirementAnalysisAgent().run(ctx)
    assert res.ok
    assert res.open_questions  # ambiguity detected
    assert res.confidence < 0.9
    assert res.outputs["functional_requirements"]


def test_requirement_agent_clean_when_specific(tmp_path):
    ctx = make_ctx(tmp_path, requirement="Shorten and redirect URLs with analytics")
    res = RequirementAnalysisAgent().run(ctx)
    assert res.ok and not res.open_questions and res.confidence >= 0.9


def test_planning_produces_tasks(tmp_path):
    upstream = {"requirements": {"functional_requirements": ["a", "b"],
                                 "non_functional_requirements": ["c"]}}
    res = PlanningAgent().run(make_ctx(tmp_path, upstream=upstream))
    assert res.ok and len(res.outputs["tasks"]) == 8
    assert res.outputs["critical_path"]


def test_architecture_impact_analysis_brownfield(tmp_path):
    inputs = {"existing_modules": [{"name": "api"}, {"name": "store"}]}
    ctx = make_ctx(tmp_path, requirement="add analytics", scenario="brownfield", inputs=inputs)
    res = ArchitectureAgent().run(ctx)
    assert res.ok
    assert res.outputs.get("impacted_modules")


def test_codegen_writes_runnable_service(tmp_path):
    ctx = make_ctx(tmp_path)
    res = CodeGenerationAgent().run(ctx)
    assert res.ok
    assert (ctx.workspace / "url_shortener" / "app.py").exists()
    assert "url_shortener/store.py" in res.artifacts


def test_codegen_hardens_on_replan(tmp_path):
    ctx = make_ctx(tmp_path, iteration=1)  # simulate a re-plan iteration
    res = CodeGenerationAgent().run(ctx)
    app = (ctx.workspace / "url_shortener" / "app.py").read_text()
    assert res.outputs["hardened"] and "X-Content-Type-Options" in app


def test_testgen_requires_codegen(tmp_path):
    # Without codegen outputs, testgen must fail (dependency contract).
    res = TestGenerationAgent().run(make_ctx(tmp_path, upstream={}))
    assert res.status == "failure"


def test_security_requests_replan_then_passes(tmp_path):
    # First pass with hardening required and no headers -> re-plan requested.
    CodeGenerationAgent().run(make_ctx(tmp_path))  # generate un-hardened code
    ctx = make_ctx(tmp_path, scenario="brownfield",
                   inputs={"require_hardening": True},
                   upstream={"codegen": {"artifact_dir": "url_shortener"}}, iteration=0)
    res = SecurityValidationAgent().run(ctx)
    assert res.replan == ["codegen"]
    assert res.outputs["critical_count"] == 0


def test_release_readiness_go_and_nogo(tmp_path):
    go_up = {
        "codegen": {"modules": ["app.py"]},
        "testgen": {"test_count": 5},
        "documentation": {"endpoints_documented": 4},
        "security": {"critical_count": 0, "passed": True},
    }
    res = ReleaseReadinessAgent().run(make_ctx(tmp_path, upstream=go_up))
    assert res.ok and res.outputs["go"]

    nogo_up = dict(go_up, security={"critical_count": 1, "passed": False})
    res2 = ReleaseReadinessAgent().run(make_ctx(tmp_path, upstream=nogo_up))
    assert res2.status == "failure" and not res2.outputs["go"]
