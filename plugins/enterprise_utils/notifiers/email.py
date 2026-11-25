"""Email notifier over the platform SMTP relay (corporate relay or Azure
Communication Services SMTP). Recipients come from the team's
``notifications.email_recipients``. If the relay needs auth, the team creates
the connection ``{tenant}_smtp`` (login/password) through its API user; no
platform credential is ever exposed to tenant pods.
"""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from typing import Any

from airflow.sdk import BaseNotifier

from enterprise_utils import notifiers, tenancy

log = logging.getLogger(__name__)


class TenantEmailNotifier(BaseNotifier):
    template_fields = ("subject",)

    def __init__(self, tenant: str | None = None, subject: str | None = None, to: list[str] | None = None):
        super().__init__()
        self.tenant = tenant
        self.subject = subject
        self.to = to

    def notify(self, context: dict[str, Any]) -> None:
        tenant = tenancy.get_tenant(self.tenant) if self.tenant else tenancy.current_tenant()
        recipients = self.to or (tenant.notifications or {}).get("email_recipients") or []
        smtp = notifiers.smtp_settings()
        if not recipients or not smtp:
            log.info(
                "tenant %s: email not configured (recipients=%s, relay=%s); skipping",
                tenant.name,
                bool(recipients),
                bool(smtp),
            )
            return

        s = notifiers.summarize(context)
        msg = EmailMessage()
        msg["From"] = smtp["from_email"]
        msg["To"] = ", ".join(recipients)
        msg["Subject"] = self.subject or f"[Airflow {tenant.name}] failure: {s['dag_id']} / {s['task_id']}"
        msg.set_content(
            "\n".join(f"{k}: {v}" for k, v in s.items() if v)
            + "\n\nThis message was sent by the Bedrock3 platform."
        )

        creds = notifiers.get_connection(f"{tenant.name}_smtp")
        user = getattr(creds, "login", None)
        password = getattr(creds, "password", None) if user else None
        with smtplib.SMTP(smtp["host"], int(smtp["port"]), timeout=30) as client:
            if smtp.get("starttls"):
                client.starttls()
            if user and password:
                client.login(user, password)
            client.send_message(msg)
