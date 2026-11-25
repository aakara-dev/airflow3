"""Trigger and wait for Azure Databricks jobs with the tenant's Entra identity.

The tenant managed identity must be added to the workspace as a service
principal with "Can Manage Run" on the job (workspace-side, not automated here).
For operator-style use the Databricks provider also works with a tenant-prefixed
connection configured for managed identity.
"""

from __future__ import annotations

import time
from typing import Any

import requests

from enterprise_utils.azure.identity import get_token

# Well-known application ID of the Azure Databricks resource in Entra ID.
AZURE_DATABRICKS_APP_ID = "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d"
TERMINAL = {"TERMINATED", "SKIPPED", "INTERNAL_ERROR"}


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {get_token(f'{AZURE_DATABRICKS_APP_ID}/.default')}"}


def run_job(
    workspace_url: str, job_id: int, job_parameters: dict[str, Any] | None = None, http=requests
) -> int:
    body: dict[str, Any] = {"job_id": job_id}
    if job_parameters:
        body["job_parameters"] = job_parameters
    resp = http.post(
        f"{workspace_url.rstrip('/')}/api/2.1/jobs/run-now", json=body, headers=_headers(), timeout=30
    )
    resp.raise_for_status()
    return int(resp.json()["run_id"])


def wait_for_run(
    workspace_url: str,
    run_id: int,
    poll_seconds: float = 30,
    timeout_seconds: float = 6 * 3600,
    http=requests,
) -> str:
    deadline = time.monotonic() + timeout_seconds
    while True:
        resp = http.get(
            f"{workspace_url.rstrip('/')}/api/2.1/jobs/runs/get",
            params={"run_id": run_id},
            headers=_headers(),
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        state = data.get("state", {})
        if state.get("life_cycle_state") in TERMINAL:
            result = state.get("result_state") or state.get("life_cycle_state")
            if result != "SUCCESS":
                raise RuntimeError(
                    f"Databricks run {run_id} finished {result}: {data.get('run_page_url', '')}"
                )
            return result
        if time.monotonic() > deadline:
            raise TimeoutError(f"Databricks run {run_id} still {state.get('life_cycle_state')} after timeout")
        time.sleep(poll_seconds)
