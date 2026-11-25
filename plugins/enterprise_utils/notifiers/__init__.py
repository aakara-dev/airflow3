"""Pluggable failure notifiers driven by each team's ``notifications`` block in
teams.yaml. A notifier is attached only when the team configured it, and every
notifier is a no-op when its configuration is missing at send time.

Usage in a DAG (optional; the cluster policy attaches them to DAG failures by default):

    from enterprise_utils.notifiers.teams_webhook import MsTeamsNotifier
    EmptyOperator(task_id="x", on_failure_callback=MsTeamsNotifier())
"""

from __future__ import annotations

import json
import os
from typing import Any

from enterprise_utils.azure.keyvault import get_team_secret  # noqa: F401  (patched in tests)

DEFAULT_SMTP_FILE = "/opt/airflow/platform/smtp.json"


def smtp_settings() -> dict[str, Any]:
    """Platform SMTP relay settings ({} when the platform has none)."""
    try:
        with open(os.environ.get("BEDROCK3_SMTP_FILE", DEFAULT_SMTP_FILE), encoding="utf-8") as fh:
            return json.load(fh) or {}
    except FileNotFoundError:
        return {}


def summarize(context: dict[str, Any]) -> dict[str, str]:
    """Fields every notifier shows, tolerant of missing context keys."""
    dag = context.get("dag")
    run = context.get("dag_run")
    ti = context.get("task_instance") or context.get("ti")
    return {
        "dag_id": getattr(dag, "dag_id", "") or getattr(ti, "dag_id", ""),
        "run_id": str(getattr(run, "run_id", "")),
        "logical_date": str(getattr(run, "logical_date", "")),
        "task_id": str(getattr(ti, "task_id", "")),
        "try_number": str(getattr(ti, "try_number", "")),
        "log_url": str(getattr(ti, "log_url", "")),
        "exception": str(context.get("exception") or context.get("reason") or ""),
    }


def tenant_failure_notifiers(tenant) -> list:
    """Notifiers configured for ``tenant`` (an enterprise_utils.tenancy.Tenant)."""
    from enterprise_utils.notifiers.email import TenantEmailNotifier
    from enterprise_utils.notifiers.teams_webhook import MsTeamsNotifier

    cfg = tenant.notifications or {}
    out: list = []
    if cfg.get("ms_teams_webhook_kv_secret"):
        out.append(MsTeamsNotifier(tenant=tenant.name))
    if cfg.get("email_recipients") and smtp_settings():
        out.append(TenantEmailNotifier(tenant=tenant.name))
    return out
