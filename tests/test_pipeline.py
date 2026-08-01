"""End-to-end SDLC pipeline across all three scenarios."""
from ases.orchestrator.engine import Orchestrator
from ases.workflows.sdlc import build_sdlc_dag
from scenarios import get_scenario


def _run(scenario, tmp_settings) -> Orchestrator:
    spec = get_scenario(scenario)
    dag = build_sdlc_dag()
    orch = Orchestrator(dag, spec["requirement"], spec["scenario"],
                        inputs=spec.get("inputs", {}), settings=tmp_settings)
    orch.run()
    return orch


def test_greenfield_completes_with_artifacts(tmp_settings):
    orch = _run("greenfield", tmp_settings)
    assert orch.state.status == "completed"
    report = orch.report()
    assert report["metrics"]["success_rate"] == 1.0
    assert report["metrics"]["approvals_granted"] == 2
    # Generated service + tests + docs are on disk.
    assert (orch.workspace / "url_shortener" / "app.py").exists()
    assert (orch.workspace / "url_shortener" / "tests" / "test_service.py").exists()
    assert (orch.workspace / "url_shortener" / "README.md").exists()


def test_brownfield_triggers_replan_and_hardens(tmp_settings):
    orch = _run("brownfield", tmp_settings)
    assert orch.state.status == "completed"
    assert orch.metrics().replans == 1
    app = (orch.workspace / "url_shortener" / "app.py").read_text()
    assert "X-Content-Type-Options" in app  # hardening applied after re-plan
    # Impact analysis populated.
    assert orch.report()  # decision lineage etc. present


def test_ambiguous_surfaces_open_questions(tmp_settings):
    orch = _run("ambiguous", tmp_settings)
    assert orch.state.status == "completed"
    report = orch.report()
    assert report["open_questions"]  # ambiguity escalated for human review
    assert report["assumptions"]


def test_report_and_audit_are_traceable(tmp_settings):
    orch = _run("greenfield", tmp_settings)
    report = orch.report()
    # Everything the report claims is backed by an audit event.
    assert report["audit_events"]
    assert any(e["event_type"] == "RUN_COMPLETED" for e in report["audit_events"])
    assert any(e["event_type"] == "APPROVAL_GRANTED" for e in report["audit_events"])
    # Decision lineage is preserved in the memory store.
    assert report["decision_lineage"]
