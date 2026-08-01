"""DAG structure, validation, and cycle detection."""
import pytest

from ases.orchestrator.dag import DAG, DAGValidationError, Node
from tests.stubs import OkAgent


def _n(nid, deps=None):
    return Node(id=nid, name=nid, agent=OkAgent(nid), depends_on=deps or [])


def test_topological_order_respects_dependencies():
    dag = DAG()
    dag.add(_n("a")).add(_n("b", ["a"])).add(_n("c", ["a"])).add(_n("d", ["b", "c"]))
    order = dag.topological_order()
    assert order.index("a") < order.index("b") < order.index("d")
    assert order.index("c") < order.index("d")


def test_unknown_dependency_rejected():
    dag = DAG()
    dag.add(_n("a", ["ghost"]))
    with pytest.raises(DAGValidationError):
        dag.validate()


def test_cycle_detected():
    dag = DAG()
    dag.add(_n("a", ["b"])).add(_n("b", ["a"]))
    with pytest.raises(DAGValidationError):
        dag.validate()


def test_transitive_dependents():
    dag = DAG()
    dag.add(_n("a")).add(_n("b", ["a"])).add(_n("c", ["b"])).add(_n("d", ["a"]))
    dag.validate()
    deps = dag.transitive_dependents("a")
    assert set(deps) == {"b", "c", "d"}
    # 'b' comes before 'c' (topological)
    assert deps.index("b") < deps.index("c")


def test_duplicate_node_rejected():
    dag = DAG()
    dag.add(_n("a"))
    with pytest.raises(DAGValidationError):
        dag.add(_n("a"))


def test_sdlc_dag_is_valid():
    from ases.workflows.sdlc import build_sdlc_dag
    dag = build_sdlc_dag()
    assert len(dag) == 11  # 10 SDLC stages + 1 verify barrier
    order = dag.topological_order()
    assert order[0] == "requirements"
    assert order[-1] == "approve_release"
    # The barrier synchronizes the parallel verify wave.
    assert dag.nodes["verify_barrier"].node_type.value == "barrier"
    assert set(dag.nodes["verify_barrier"].depends_on) == {"testgen", "documentation", "security"}
