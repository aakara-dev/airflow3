"""Cluster policies (airflow_local_settings.py) against a real Airflow 3.4 DagBag."""

from __future__ import annotations

import textwrap

HEADER = textwrap.dedent(
    """
    import pendulum
    from airflow.sdk import DAG
    from airflow.providers.standard.operators.empty import EmptyOperator
    from airflow.providers.standard.operators.bash import BashOperator
    START = pendulum.datetime(2026, 1, 1, tz="UTC")
    """
)


def dag_src(body: str, dag_id: str = "dag1") -> str:
    return (
        HEADER
        + textwrap.dedent(
            f"""
        with DAG({dag_id!r}, start_date=START, schedule=None) as dag:
        """
        )
        + textwrap.indent(textwrap.dedent(body), "    ")
    )


def only_error(bag) -> str:
    assert not bag.dags, f"expected the DAG to be rejected, got {list(bag.dags)}"
    assert len(bag.import_errors) == 1, bag.import_errors
    return next(iter(bag.import_errors.values()))


# --- dag_id auto-prefixing ----------------------------------------------------


def test_dag_id_is_prefixed_with_the_bundle_tenant(parse):
    bag = parse("lion_dev", dag_src("EmptyOperator(task_id='t')"))
    assert list(bag.dags) == ["lion_dev_dag1"]
    assert bag.dags["lion_dev_dag1"].tasks[0].dag_id == "lion_dev_dag1"


def test_already_prefixed_dag_id_is_kept(parse):
    bag = parse("lion_dev", dag_src("EmptyOperator(task_id='t')", dag_id="lion_dev_dag1"))
    assert list(bag.dags) == ["lion_dev_dag1"]


def test_dag_claiming_another_tenant_is_rejected(parse):
    err = only_error(parse("lion_dev", dag_src("EmptyOperator(task_id='t')", dag_id="mvis_dev_steal")))
    assert "claims tenant 'mvis_dev'" in err


def test_dag_outside_a_tenant_bundle_is_rejected():
    # Airflow already refuses bundles missing from the config; this covers a
    # configured bundle that is not a tenant (e.g. a future platform bundle).
    import pytest
    from airflow.exceptions import AirflowClusterPolicyViolation
    from airflow.sdk import DAG

    import airflow_local_settings as als

    dag = DAG("dag1", schedule=None)
    dag.bundle_name = "dags-folder"
    with pytest.raises(AirflowClusterPolicyViolation, match="not loaded from a tenant bundle"):
        als.dag_policy(dag)


def test_dag_gets_tenant_tags_and_access_control(parse):
    dag = parse("mvis_dev", dag_src("EmptyOperator(task_id='t')")).dags["mvis_dev_dag1"]
    assert {"tenant:mvis_dev", "team:mvis", "env:dev"} <= set(dag.tags)
    # Only the tenant role, whatever the author wrote.
    assert set(dag.access_control) == {"mvis_dev_user"}
    assert dag.access_control["mvis_dev_user"]["DAGs"] >= {"can_read", "can_edit"}


def test_author_supplied_access_control_is_replaced(parse):
    src = HEADER + textwrap.dedent(
        """
        with DAG("dag1", start_date=START, schedule=None,
                 access_control={"mvis_dev_user": {"DAGs": {"can_read"}}}) as dag:
            EmptyOperator(task_id="t")
        """
    )
    dag = parse("lion_dev", src).dags["lion_dev_dag1"]
    assert set(dag.access_control) == {"lion_dev_user"}


# --- task-level prefix enforcement ----------------------------------------------


def test_unprefixed_conn_id_is_rejected(parse):
    src = dag_src(
        """
        from airflow.providers.common.sql.operators.sql import SQLExecuteQueryOperator
        SQLExecuteQueryOperator(task_id='q', conn_id='shared_oracle', sql='select 1')
        """
    )
    err = only_error(parse("lion_dev", src))
    assert "conn_id 'shared_oracle' is not tenant-prefixed" in err


def test_cross_tenant_conn_id_is_rejected(parse):
    src = dag_src(
        """
        from airflow.providers.common.sql.operators.sql import SQLExecuteQueryOperator
        SQLExecuteQueryOperator(task_id='q', conn_id='mvis_dev_oracle', sql='select 1')
        """
    )
    assert "belongs to tenant 'mvis_dev'" in only_error(parse("lion_dev", src))


def test_prefixed_conn_id_is_accepted(parse):
    src = dag_src(
        """
        from airflow.providers.common.sql.operators.sql import SQLExecuteQueryOperator
        SQLExecuteQueryOperator(task_id='q', conn_id='lion_dev_oracle', sql='select 1')
        """
    )
    assert list(parse("lion_dev", src).dags) == ["lion_dev_dag1"]


def test_unprefixed_pool_is_rejected(parse):
    err = only_error(parse("lion_dev", dag_src("EmptyOperator(task_id='t', pool='shared')")))
    assert "pool 'shared'" in err


def test_team_default_pool_is_accepted(parse):
    task = parse("lion_dev", dag_src("EmptyOperator(task_id='t')")).dags["lion_dev_dag1"].tasks[0]
    assert task.pool == "default_pool_lion_dev"


def test_templated_variable_of_another_tenant_is_rejected(parse):
    src = dag_src("BashOperator(task_id='t', bash_command='echo {{ var.value.mvis_dev_secret }}')")
    assert "variable 'mvis_dev_secret'" in only_error(parse("lion_dev", src))


def test_templated_own_variable_and_connection_are_accepted(parse):
    src = dag_src(
        "BashOperator(task_id='t', bash_command='echo {{ var.json.lion_dev_cfg.x }} {{ conn.lion_dev_pg.host }}')"
    )
    assert list(parse("lion_dev", src).dags) == ["lion_dev_dag1"]


def test_templated_foreign_connection_is_rejected(parse):
    src = dag_src("BashOperator(task_id='t', bash_command='echo {{ conn.platform_dags_wasb.host }}')")
    assert "connection 'platform_dags_wasb'" in only_error(parse("lion_dev", src))


def test_executor_config_cannot_change_service_account(parse):
    src = dag_src(
        """
        from kubernetes.client import models as k8s
        EmptyOperator(task_id='t', executor_config={
            "pod_override": k8s.V1Pod(spec=k8s.V1PodSpec(service_account_name="airflow-platform", containers=[]))
        })
        """
    )
    assert "service account" in only_error(parse("lion_dev", src))


# --- pod_mutation_hook ----------------------------------------------------------


def _pod(dag_id: str, sa: str, host_path: bool = False):
    from kubernetes.client import models as k8s

    volumes = [k8s.V1Volume(name="h", host_path=k8s.V1HostPathVolumeSource(path="/"))] if host_path else []
    return k8s.V1Pod(
        metadata=k8s.V1ObjectMeta(annotations={"dag_id": dag_id}, labels={}),
        spec=k8s.V1PodSpec(
            service_account_name=sa, containers=[k8s.V1Container(name="base")], volumes=volumes
        ),
    )


def test_pod_mutation_forces_tenant_service_account():
    import airflow_local_settings as als

    pod = _pod("lion_dev_dag1", sa="airflow-mvis-dev")
    als.pod_mutation_hook(pod)
    assert pod.spec.service_account_name == "airflow-lion-dev"
    assert pod.metadata.labels["bedrock3/tenant"] == "lion_dev"
    assert pod.metadata.labels["azure.workload.identity/use"] == "true"
    assert pod.spec.automount_service_account_token is False


def test_pod_mutation_strips_host_path_volumes():
    import airflow_local_settings as als

    pod = _pod("lion_dev_dag1", sa="airflow-lion-dev", host_path=True)
    als.pod_mutation_hook(pod)
    assert pod.spec.volumes == []


def test_pod_mutation_ignores_non_airflow_pods():
    from kubernetes.client import models as k8s

    import airflow_local_settings as als

    pod = k8s.V1Pod(
        metadata=k8s.V1ObjectMeta(annotations={}), spec=k8s.V1PodSpec(containers=[], service_account_name="x")
    )
    als.pod_mutation_hook(pod)
    assert pod.spec.service_account_name == "x"


# --- default failure notifiers --------------------------------------------------


def test_configured_tenant_dag_gets_failure_notifiers(parse):
    from enterprise_utils.notifiers.teams_webhook import MsTeamsNotifier

    dag = parse("mvis_dev", dag_src("EmptyOperator(task_id='t')")).dags["mvis_dev_dag1"]
    assert any(isinstance(cb, MsTeamsNotifier) for cb in dag.on_failure_callback)


def test_unconfigured_tenant_dag_gets_no_notifiers(parse):
    dag = parse("lion_dev", dag_src("EmptyOperator(task_id='t')")).dags["lion_dev_dag1"]
    assert not dag.on_failure_callback
