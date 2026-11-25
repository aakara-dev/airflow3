"""Declarative team config -> metadata DB with team_name taken from the storage path."""

from __future__ import annotations

import pytest

VARS = """
lion_dev_threshold: "10"
lion_dev_cfg:
  value: {"a": 1}
  description: thresholds
lion_dev_token:
  kv_secret: api-token
"""

CONNS = """
lion_dev_oracle:
  conn_type: oracle
  host: ora.internal
  port: 1521
  login: etl
  password_kv_secret: oracle-pw
  extra: {"service_name": "ORCL"}
"""


class FakeVault:
    def __init__(self, secrets):
        self.secrets = secrets
        self.calls = []

    def __call__(self, tenant, name):
        self.calls.append((tenant, name))
        return self.secrets[name]


@pytest.fixture
def db(airflow_db):
    from airflow.models import Connection, Variable
    from airflow.utils.session import create_session

    yield
    with create_session() as s:
        s.query(Variable).filter(Variable.key.like("lion_dev_%")).delete(synchronize_session=False)
        s.query(Connection).filter(Connection.conn_id.like("lion_dev_%")).delete(synchronize_session=False)


def _vars():
    from airflow.models import Variable
    from airflow.utils.session import create_session

    with create_session() as s:
        return {v.key: (v.val, v.team_name, v.description) for v in s.query(Variable).all()}


def test_variables_are_written_team_scoped(db):
    from enterprise_utils import config_sync

    vault = FakeVault({"api-token": "s3cr3t"})
    report = config_sync.apply_tenant("lion_dev", VARS, "", vault)
    assert report.errors == []
    got = _vars()
    assert got["lion_dev_threshold"][:2] == ("10", "lion_dev")
    assert got["lion_dev_cfg"][0] == '{"a": 1}'
    assert got["lion_dev_token"][0] == "s3cr3t"
    assert vault.calls == [("lion_dev", "api-token")]


def test_connection_password_comes_from_team_vault(db):
    from airflow.models import Connection
    from airflow.utils.session import create_session

    from enterprise_utils import config_sync

    config_sync.apply_tenant("lion_dev", "", CONNS, FakeVault({"oracle-pw": "pw"}))
    with create_session() as s:
        c = s.query(Connection).filter_by(conn_id="lion_dev_oracle").one()
        assert (c.team_name, c.host, c.port, c.password, c.extra_dejson) == (
            "lion_dev",
            "ora.internal",
            1521,
            "pw",
            {"service_name": "ORCL"},
        )


def test_unprefixed_or_foreign_keys_are_reported_not_written(db):
    from enterprise_utils import config_sync

    report = config_sync.apply_tenant(
        "lion_dev", "shared: x\nmvis_dev_y: z\nlion_dev_ok: 1\n", "", FakeVault({})
    )
    assert len(report.errors) == 2
    got = _vars()
    assert "shared" not in got and "mvis_dev_y" not in got and "lion_dev_ok" in got


def test_removed_managed_entries_are_pruned_but_manual_ones_kept(db):
    from airflow.models import Variable
    from airflow.utils.session import create_session

    from enterprise_utils import config_sync

    config_sync.apply_tenant("lion_dev", "lion_dev_a: 1\nlion_dev_b: 2\n", "", FakeVault({}))
    with create_session() as s:
        s.add(Variable(key="lion_dev_manual", val="m", team_name="lion_dev"))
    config_sync.apply_tenant("lion_dev", "lion_dev_a: 1\n", "", FakeVault({}))
    got = _vars()
    assert "lion_dev_a" in got and "lion_dev_b" not in got and "lion_dev_manual" in got


def test_value_changes_are_applied(db):
    from enterprise_utils import config_sync

    config_sync.apply_tenant("lion_dev", "lion_dev_a: 1\n", "", FakeVault({}))
    config_sync.apply_tenant("lion_dev", "lion_dev_a: 2\n", "", FakeVault({}))
    assert _vars()["lion_dev_a"][0] == "2"
