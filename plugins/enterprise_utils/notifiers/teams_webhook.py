"""Microsoft Teams notifier: Adaptive Card through a Teams Workflows/incoming webhook.

The webhook URL is a secret, so it lives in the team Key Vault under the name
given by ``notifications.ms_teams_webhook_kv_secret`` and is read with the
tenant identity at send time.
"""

from __future__ import annotations

import logging
from typing import Any

import requests
from airflow.sdk import BaseNotifier

from enterprise_utils import notifiers, tenancy

log = logging.getLogger(__name__)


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
        secret_name = (tenant.notifications or {}).get("ms_teams_webhook_kv_secret")
        if not secret_name:
            log.info("tenant %s has no Teams webhook configured; skipping", tenant.name)
            return
        url = notifiers.get_team_secret(tenant.name, secret_name)
        if not url:
            log.warning("tenant %s: secret %s not found in team vault; skipping", tenant.name, secret_name)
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
