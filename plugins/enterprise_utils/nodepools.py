"""Choose the AKS worker node pool a task runs on.

The platform renders the allowed worker pools into nodepools.json (from the
Terraform variable ``worker_node_pools``); the first one is the default. The
system pool and the pool hosting the Airflow core are never offered to tasks.

KubernetesExecutor tasks select a pool with a pod override:

    from enterprise_utils import nodepools
    BashOperator(task_id="big", bash_command="...", executor_config=nodepools.k8s("workernodepool2"))

CeleryExecutor tasks select the pool through the queue its workers consume:

    PythonOperator(task_id="small", python_callable=f, executor="CeleryExecutor",
                   queue=nodepools.celery("workernodepool1"))

Both are checked by the cluster policy, and pod_mutation_hook resets any other
node selector at launch.
"""

from __future__ import annotations

import functools
import json
import os
from typing import Any

AGENTPOOL_LABEL = "kubernetes.azure.com/agentpool"
DEFAULT_NODEPOOLS_FILE = "/opt/airflow/platform/nodepools.json"


class NodePoolError(ValueError):
    """A task asked for a node pool tasks may not use."""


@functools.cache
def load(path: str | None = None) -> dict[str, Any]:
    """``{"default": name, "pools": {name: {"tolerations": [...]}}}``; empty when not configured."""
    path = path or os.environ.get("BEDROCK3_NODEPOOLS_FILE", DEFAULT_NODEPOOLS_FILE)
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh) or {}
    except FileNotFoundError:
        return {}


def worker_pools() -> dict[str, dict[str, Any]]:
    return load().get("pools") or {}


def default_pool() -> str | None:
    return load().get("default")


def require_pool(name: str) -> dict[str, Any]:
    pools = worker_pools()
    if not pools:
        # No pool list (e.g. team CI import-check outside the cluster): nothing to
        # validate against; on the platform the file always exists and the
        # cluster policy / pod_mutation_hook enforce it.
        return {}
    if name not in pools:
        raise NodePoolError(f"node pool {name!r} is not a worker pool; choose one of {sorted(pools)}")
    return pools[name]


def tolerations(name: str) -> list[dict[str, Any]]:
    return list(require_pool(name).get("tolerations") or [])


def k8s(pool: str) -> dict[str, Any]:
    """executor_config that runs a KubernetesExecutor task on ``pool``."""
    from kubernetes.client import models as k8s_models

    return {
        "pod_override": k8s_models.V1Pod(
            spec=k8s_models.V1PodSpec(
                containers=[],
                node_selector={AGENTPOOL_LABEL: pool},
                tolerations=[k8s_models.V1Toleration(**t) for t in tolerations(pool)] or None,
            )
        )
    }


def celery(pool: str) -> str:
    """Queue name for a CeleryExecutor task on ``pool`` (one worker Deployment per pool)."""
    require_pool(pool)
    return pool
