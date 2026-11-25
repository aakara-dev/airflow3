"""Notifiers fire only for tenants that configured them; payloads are correct."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from enterprise_utils import notifiers, tenancy
from enterprise_utils.notifiers import email as email_mod
from enterprise_utils.notifiers import teams_webhook


def _context():
    ti = SimpleNamespace(task_id="load", try_number=2, log_url="https://airflow/log", state="failed")
    return {
        "dag": SimpleNamespace(dag_id="mvis_dev_daily"),
        "dag_run": SimpleNamespace(run_id="scheduled__2026-11-25", logical_date="2026-11-25T00:00:00+00:00"),
        "ti": ti,
        "task_instance": ti,
        "exception": RuntimeError("boom"),
    }


@pytest.fixture
def secrets(monkeypatch):
    """Fake team connections keyed by conn_id."""
    store: dict[str, SimpleNamespace] = {}
    calls = []

    def fake_conn(conn_id):
        calls.append(conn_id)
        return store.get(conn_id)

    def fake_secret(conn_id):
        conn = fake_conn(conn_id)
        return conn.password if conn else None

    monkeypatch.setattr(notifiers, "get_connection", fake_conn)
    monkeypatch.setattr(notifiers, "get_conn_secret", fake_secret)
    return SimpleNamespace(store=store, calls=calls)


@pytest.fixture
def smtp_file(tmp_path, monkeypatch):
    p = tmp_path / "smtp.json"
    p.write_text(
        json.dumps({"host": "relay.internal", "port": 25, "from_email": "airflow@corp", "starttls": False})
    )
    monkeypatch.setenv("BEDROCK3_SMTP_FILE", str(p))
    return p


def test_no_notifiers_for_unconfigured_tenant():
    assert notifiers.tenant_failure_notifiers(tenancy.get_tenant("lion_dev")) == []


def test_configured_tenant_gets_teams_and_email_notifiers(smtp_file):
    kinds = {type(n) for n in notifiers.tenant_failure_notifiers(tenancy.get_tenant("mvis_dev"))}
    assert kinds == {teams_webhook.MsTeamsNotifier, email_mod.TenantEmailNotifier}


def test_email_notifier_skipped_when_platform_has_no_smtp(monkeypatch, tmp_path):
    monkeypatch.setenv("BEDROCK3_SMTP_FILE", str(tmp_path / "missing.json"))
    kinds = {type(n) for n in notifiers.tenant_failure_notifiers(tenancy.get_tenant("mvis_dev"))}
    assert kinds == {teams_webhook.MsTeamsNotifier}


def test_teams_notifier_posts_adaptive_card_to_team_webhook(secrets, monkeypatch):
    secrets.store["mvis_dev_ms_teams_webhook"] = SimpleNamespace(
        login=None, password="https://example.webhook.office.com/hook"
    )
    posted = []
    monkeypatch.setattr(teams_webhook, "_post", lambda url, payload: posted.append((url, payload)))

    teams_webhook.MsTeamsNotifier(tenant="mvis_dev").notify(_context())

    url, payload = posted[0]
    assert url == "https://example.webhook.office.com/hook"
    card = payload["attachments"][0]
    assert card["contentType"] == "application/vnd.microsoft.card.adaptive"
    body_text = json.dumps(card["content"]["body"])
    assert "mvis_dev_daily" in body_text and "load" in body_text and "boom" in body_text
    assert card["content"]["actions"][0]["url"] == "https://airflow/log"


def test_teams_notifier_is_noop_without_webhook(secrets, monkeypatch):
    posted = []
    monkeypatch.setattr(teams_webhook, "_post", lambda url, payload: posted.append(url))
    teams_webhook.MsTeamsNotifier(tenant="lion_dev").notify(_context())
    assert posted == [] and secrets.calls == []


def test_email_notifier_sends_through_relay(secrets, smtp_file, monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            sent.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self):
            sent.append(("starttls",))

        def login(self, u, p):
            sent.append(("login", u))

        def send_message(self, msg):
            sent.append(("send", msg["To"], msg["From"], msg["Subject"]))

    monkeypatch.setattr(email_mod.smtplib, "SMTP", FakeSMTP)
    email_mod.TenantEmailNotifier(tenant="mvis_dev").notify(_context())

    assert ("connect", "relay.internal", 25) in sent
    send = [s for s in sent if s[0] == "send"][0]
    assert send[1] == "mvis-alerts@company.com" and send[2] == "airflow@corp"
    assert "mvis_dev_daily" in send[3]
    assert not any(s[0] == "login" for s in sent)  # no {tenant}_smtp connection -> unauthenticated relay


def test_email_notifier_logs_in_with_team_smtp_connection(secrets, smtp_file, monkeypatch):
    secrets.store["mvis_dev_smtp"] = SimpleNamespace(login="acs-user", password="pw")
    logins = []

    class FakeSMTP:
        def __init__(self, *a, **k): ...
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self): ...
        def login(self, u, p):
            logins.append((u, p))

        def send_message(self, msg): ...

    monkeypatch.setattr(email_mod.smtplib, "SMTP", FakeSMTP)
    email_mod.TenantEmailNotifier(tenant="mvis_dev").notify(_context())
    assert logins == [("acs-user", "pw")]


def test_email_notifier_is_noop_without_recipients(secrets, smtp_file, monkeypatch):
    monkeypatch.setattr(email_mod.smtplib, "SMTP", lambda *a, **k: pytest.fail("must not connect"))
    email_mod.TenantEmailNotifier(tenant="lion_dev").notify(_context())
