"""Node pool selection: helper output, cluster policy and pod_mutation_hook."""

from __future__ import annotations

import pytest
from test_policies import dag_src, only_error

from enterprise_utils import nodepools

BIG_TOLERATION = {"key": "workload", "operator": "Equal", "value": "big", "effect": "NoSchedule"}


def test_k8s_helper_selects_pool_and_its_tolerations():
    spec = nodepools.k8s("workernodepool2")["pod_override"].spec
    assert spec.node_selector == {nodepools.AGENTPOOL_LABEL: "workernodepool2"}
    assert [t.to_dict() for t in spec.tolerations] == [{**BIG_TOLERATION, "toleration_seconds": None}]
    assert nodepools.k8s("workernodepool1")["pod_override"].spec.tolerations is None


@pytest.mark.parametrize("pool", ["system", "core", "nope"])
def test_helpers_refuse_non_worker_pools(pool):
    with pytest.raises(nodepools.NodePoolError, match="not a worker pool"):
        nodepools.k8s(pool)
    with pytest.raises(nodepools.NodePoolError):
        nodepools.celery(pool)


def test_helpers_are_permissive_without_a_pool_list(monkeypatch, tmp_path):
    monkeypatch.setenv("BEDROCK3_NODEPOOLS_FILE", str(tmp_path / "missing.json"))
    nodepools.load.cache_clear()
    try:
        assert nodepools.celery("workernodepool9") == "workernodepool9"
        assert nodepools.k8s("workernodepool9")["pod_override"].spec.node_selector == {
            nodepools.AGENTPOOL_LABEL: "workernodepool9"
        }
    finally:
        nodepools.load.cache_clear()


def test_celery_queue_is_the_pool_name():
    assert nodepools.celery("workernodepool2") == "workernodepool2"


# --- cluster policy ------------------------------------------------------------------


def test_policy_accepts_helper_output(parse):
    src = dag_src(
        """
        from enterprise_utils import nodepools
        EmptyOperator(task_id='t', executor_config=nodepools.k8s('workernodepool2'))
        EmptyOperator(task_id='c', queue=nodepools.celery('workernodepool1'))
        """
    )
    assert list(parse("lion_dev", src).dags) == ["lion_dev_dag1"]


def test_policy_rejects_system_pool_selector(parse):
    src = dag_src(
        """
        from kubernetes.client import models as k8s
        EmptyOperator(task_id='t', executor_config={"pod_override": k8s.V1Pod(spec=k8s.V1PodSpec(
            containers=[], node_selector={"kubernetes.azure.com/agentpool": "system"}))})
        """
    )
    assert "not a worker pool" in only_error(parse("lion_dev", src))


def test_policy_rejects_other_selector_keys_and_affinity(parse):
    src = dag_src(
        """
        from kubernetes.client import models as k8s
        EmptyOperator(task_id='t', executor_config={"pod_override": k8s.V1Pod(spec=k8s.V1PodSpec(
            containers=[], node_selector={"kubernetes.azure.com/mode": "system"}))})
        """
    )
    assert "nodeSelector may only use" in only_error(parse("lion_dev", src))
    src = dag_src(
        """
        from kubernetes.client import models as k8s
        EmptyOperator(task_id='t', executor_config={"pod_override": k8s.V1Pod(spec=k8s.V1PodSpec(
            containers=[], affinity=k8s.V1Affinity(node_affinity=k8s.V1NodeAffinity())))})
        """
    )
    assert "nodeAffinity" in only_error(parse("lion_dev", src))


def test_policy_rejects_unknown_celery_queue(parse):
    src = dag_src("EmptyOperator(task_id='t', queue='system')")
    assert "queue" in only_error(parse("lion_dev", src))


# --- pod_mutation_hook -----------------------------------------------------------------


def _pod(node_selector=None, tolerations=None, affinity=None):
    from kubernetes.client import models as k8s

    return k8s.V1Pod(
        metadata=k8s.V1ObjectMeta(annotations={"dag_id": "lion_dev_dag1"}, labels={}),
        spec=k8s.V1PodSpec(
            containers=[k8s.V1Container(name="base")],
            node_selector=node_selector,
            tolerations=tolerations,
            affinity=affinity,
        ),
    )


def test_hook_pins_unknown_or_missing_pool_to_default():
    import airflow_local_settings as als

    for selector in (None, {nodepools.AGENTPOOL_LABEL: "system"}, {"other": "x"}):
        pod = _pod(selector)
        als.pod_mutation_hook(pod)
        assert pod.spec.node_selector == {nodepools.AGENTPOOL_LABEL: "workernodepool1"}


def test_hook_keeps_chosen_worker_pool_and_only_its_tolerations():
    from kubernetes.client import models as k8s

    import airflow_local_settings as als

    pod = _pod(
        {nodepools.AGENTPOOL_LABEL: "workernodepool2"},
        tolerations=[
            k8s.V1Toleration(**BIG_TOLERATION),
            k8s.V1Toleration(key="CriticalAddonsOnly", operator="Exists"),
        ],
        affinity=k8s.V1Affinity(node_affinity=k8s.V1NodeAffinity()),
    )
    als.pod_mutation_hook(pod)
    assert pod.spec.node_selector == {nodepools.AGENTPOOL_LABEL: "workernodepool2"}
    assert [t.key for t in pod.spec.tolerations] == ["workload"]
    assert pod.spec.affinity.node_affinity is None
