"""Bedrock3 cluster policies, imported by every Airflow component and task pod.

Tenant identity comes from the DAG bundle the file was loaded from
(``dag.bundle_name``), which Airflow sets before policies run. A file cannot
choose its bundle: the bundle is a storage prefix only that team's CI can write.

Rules
  * dag_id is auto-prefixed with "{tenant}_"; ids claiming another tenant are rejected.
  * conn ids, pools and templated var/conn references must carry "{tenant}_"
    (or the team default pool Airflow assigns).
  * DAG-level FAB permissions go to the "{tenant}_user" role only.
  * executor_config may not swap the pod identity; pod_mutation_hook re-asserts it.
  * node selection: executor_config may target only a worker node pool
    (enterprise_utils.nodepools), and the Celery queue must name one;
    pod_mutation_hook resets anything else to the default worker pool.

Runtime isolation does not rest on these checks alone: in multi-team mode the
Execution API scopes Variables/Connections to the task's team, and each tenant
pod runs with its own Azure identity.
"""

from __future__ import annotations

import re
from typing import Any

from airflow.exceptions import AirflowClusterPolicyViolation

from enterprise_utils import guards, nodepools, tenancy

guards.register()

TENANT_ROLE_PERMISSIONS = {
    "DAGs": {"can_read", "can_edit", "can_delete"},
    # FAB accepts only read/create/delete/menu_access for per-DAG "DAG Runs".
    "DAG Runs": {"can_read", "can_create", "can_delete"},
}

_TEMPLATE_REFS = (
    ("variable", re.compile(r"\bvar\.(?:value|json)\.(?:get\(\s*['\"])?([A-Za-z_][A-Za-z0-9_]*)")),
    ("connection", re.compile(r"\bconn\.(?:get\(\s*['\"])?([A-Za-z_][A-Za-z0-9_]*)")),
)


def _violation(exc: Exception | str) -> AirflowClusterPolicyViolation:
    return AirflowClusterPolicyViolation(f"[bedrock3] {exc}")


def _tenant_of_dag(dag) -> str:
    tenant = getattr(dag, "bundle_name", None)
    if not tenancy.is_tenant(tenant):
        raise _violation(f"DAG {dag.dag_id!r} was not loaded from a tenant bundle (bundle={tenant!r})")
    return tenant


def dag_policy(dag) -> None:
    tenant = _tenant_of_dag(dag)
    try:
        dag.dag_id = tenancy.prefixed(dag.dag_id, tenant)
    except tenancy.TenancyViolation as exc:
        raise _violation(exc) from None

    t = tenancy.get_tenant(tenant)
    dag.tags = set(dag.tags or ()) | {f"tenant:{tenant}", f"team:{t.team}", f"env:{t.env}"}
    # Replace whatever the author wrote: only the tenant's own role gets DAG access.
    dag.access_control = {f"{tenant}_user": {k: set(v) for k, v in TENANT_ROLE_PERMISSIONS.items()}}

    if dag.on_failure_callback is None:
        from enterprise_utils.notifiers import tenant_failure_notifiers

        notifiers = tenant_failure_notifiers(t)
        if notifiers:
            dag.on_failure_callback = notifiers


def _walk_strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _walk_strings(v)
    elif isinstance(value, list | tuple | set):
        for v in value:
            yield from _walk_strings(v)


def _check(resource_id: str, tenant: str, kind: str, task) -> None:
    try:
        tenancy.require_owned(resource_id, tenant, kind)
    except tenancy.TenancyViolation as exc:
        raise _violation(f"task {task.task_id!r}: {exc}") from None


def task_policy(task) -> None:
    dag = getattr(task, "dag", None)
    tenant = getattr(dag, "bundle_name", None)
    if not tenancy.is_tenant(tenant):
        return  # dag_policy has already rejected the DAG

    for attr, value in vars(task).items():
        if attr.endswith("conn_id") and isinstance(value, str) and value:
            _check(value, tenant, "conn_id", task)

    if task.pool != tenancy.parse_tenant(tenant).default_pool:
        _check(task.pool, tenant, "pool", task)

    for field in getattr(task, "template_fields", ()):
        for text in _walk_strings(getattr(task, field, None)):
            for kind, pattern in _TEMPLATE_REFS:
                for ref in pattern.findall(text):
                    _check(ref, tenant, kind, task)

    pod = (task.executor_config or {}).get("pod_override")
    spec = getattr(pod, "spec", None)
    if spec is not None:
        expected = tenancy.parse_tenant(tenant).service_account
        if spec.service_account_name not in (None, expected):
            raise _violation(f"task {task.task_id!r}: executor_config may not change the service account")
        if any(getattr(v, "host_path", None) for v in spec.volumes or ()):
            raise _violation(f"task {task.task_id!r}: hostPath volumes are not allowed")
        _check_node_selection(task, spec)

    queue = getattr(task, "queue", None)
    if nodepools.worker_pools() and queue and queue != "default":
        try:
            nodepools.celery(queue)
        except nodepools.NodePoolError as exc:
            raise _violation(f"task {task.task_id!r}: queue: {exc}") from None


def _check_node_selection(task, spec) -> None:
    if not nodepools.worker_pools():
        return
    selector = dict(spec.node_selector or {})
    if set(selector) - {nodepools.AGENTPOOL_LABEL}:
        raise _violation(
            f"task {task.task_id!r}: nodeSelector may only use {nodepools.AGENTPOOL_LABEL!r} "
            "(use enterprise_utils.nodepools.k8s)"
        )
    if nodepools.AGENTPOOL_LABEL in selector:
        try:
            nodepools.require_pool(selector[nodepools.AGENTPOOL_LABEL])
        except nodepools.NodePoolError as exc:
            raise _violation(f"task {task.task_id!r}: {exc}") from None
    if getattr(getattr(spec, "affinity", None), "node_affinity", None) is not None:
        raise _violation(
            f"task {task.task_id!r}: nodeAffinity is not allowed (use enterprise_utils.nodepools.k8s)"
        )


def pod_mutation_hook(pod) -> None:
    """Re-assert tenant identity on every pod the KubernetesExecutor launches."""
    annotations = (pod.metadata.annotations or {}) if pod.metadata else {}
    tenant = tenancy.tenant_of(annotations.get("dag_id"))
    if tenant is None or not tenancy.is_tenant(tenant):
        return

    t = tenancy.parse_tenant(tenant)
    pod.metadata.labels = {
        **(pod.metadata.labels or {}),
        "bedrock3/tenant": tenant,
        "azure.workload.identity/use": "true",
    }
    pod.spec.service_account_name = t.service_account
    pod.spec.automount_service_account_token = False
    pod.spec.host_network = False
    pod.spec.host_pid = False
    pod.spec.volumes = [v for v in pod.spec.volumes or () if not getattr(v, "host_path", None)]
    for c in pod.spec.containers or ():
        if c.security_context is not None:
            c.security_context.privileged = False
            c.security_context.allow_privilege_escalation = False
    _pin_worker_pool(pod)


def _pin_worker_pool(pod) -> None:
    """Keep task pods on a worker pool whatever the executor_config said."""
    if not nodepools.worker_pools():
        return
    pool = (pod.spec.node_selector or {}).get(nodepools.AGENTPOOL_LABEL)
    if pool not in nodepools.worker_pools():
        pool = nodepools.default_pool()
    pod.spec.node_selector = {nodepools.AGENTPOOL_LABEL: pool}
    if pod.spec.affinity is not None:
        pod.spec.affinity.node_affinity = None
    allowed = nodepools.tolerations(pool)
    pod.spec.tolerations = [t for t in pod.spec.tolerations or () if _toleration_dict(t) in allowed] or None


def _toleration_dict(t) -> dict:
    get = t.get if isinstance(t, dict) else lambda k: getattr(t, k, None)
    keys = ("key", "operator", "value", "effect")
    return {k: get(k) for k in keys if get(k) is not None}
