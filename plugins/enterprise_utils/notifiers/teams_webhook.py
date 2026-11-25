"""Microsoft Teams notifier: Adaptive Card through a Teams Workflows/incoming webhook.

Enabled per team with ``notifications.ms_teams_webhook: true`` in teams.yaml.
The webhook URL is a secret, so it lives in the password of the tenant's
connection ``{tenant}_ms_teams_webhook`` (created by the team through its API
user) and is read through the team-scoped Execution API at send time.
"""

from __future__ import annotations

import logging
from typing import Any

import requests
from airflow.sdk import BaseNotifier

from enterprise_utils import notifiers, tenancy

log = logging.getLogger(__name__)


def webhook_conn_id(tenant: str) -> str:
    return f"{tenant}_ms_teams_webhook"


def _post(url: str, payload: dict[str, Any]) -> None:
    resp = requests.post(url, json=payload, timeout=15)
    resp.raise_for_status()


def adaptive_card(
    title: str, facts: dict[str, str], log_url: str, color: str = "Attention"
) -> dict[str, Any]:
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": {
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.4",
                    "body": [
                        {
                            "type": "TextBlock",
                            "text": title,
                            "weight": "Bolder",
                            "size": "Medium",
                            "color": color,
                            "wrap": True,
                        },
                        {
                            "type": "FactSet",
                            "facts": [{"title": k, "value": v} for k, v in facts.items() if v],
                        },
                    ],
                    "actions": [{"type": "Action.OpenUrl", "title": "View log", "url": log_url}]
                    if log_url
                    else [],
                },
            }
        ],
    }


class MsTeamsNotifier(BaseNotifier):
    template_fields = ("title",)

    def __init__(self, tenant: str | None = None, title: str | None = None):
        super().__init__()
        self.tenant = tenant
        self.title = title

    def notify(self, context: dict[str, Any]) -> None:
        tenant = tenancy.get_tenant(self.tenant) if self.tenant else tenancy.current_tenant()
        if not (tenant.notifications or {}).get("ms_teams_webhook"):
            log.info("tenant %s has no Teams webhook configured; skipping", tenant.name)
            return
        conn_id = webhook_conn_id(tenant.name)
        url = notifiers.get_conn_secret(conn_id)
        if not url:
            log.warning("tenant %s: connection %s has no webhook URL; skipping", tenant.name, conn_id)
            return
        s = notifiers.summarize(context)
        title = self.title or f"Airflow failure: {s['dag_id']}"
        facts = {
            "DAG": s["dag_id"],
            "Task": s["task_id"],
            "Run": s["run_id"],
            "Try": s["try_number"],
            "Error": s["exception"][:500],
        }
        _post(url, adaptive_card(title, facts, s["log_url"]))
