"""Write-time guard: every Variable/Connection row must match its team_name."""

from __future__ import annotations

import pytest


@pytest.fixture
def session(airflow_db):
    from airflow.utils.session import create_session

    with create_session() as s:
        yield s
        s.rollback()


def _var(key, team):
    from airflow.models import Variable

    return Variable(key=key, val="v", team_name=team)


def _conn(conn_id, team):
    from airflow.models import Connection

    return Connection(conn_id=conn_id, conn_type="http", team_name=team)


@pytest.mark.parametrize("make", [_var, _conn])
def test_team_row_with_own_prefix_is_accepted(session, make):
    session.add(make("lion_dev_ok", "lion_dev"))
    session.flush()


@pytest.mark.parametrize("make", [_var, _conn])
def test_team_row_with_foreign_prefix_is_rejected(session, make):
    from enterprise_utils.tenancy import TenancyViolation

    session.add(make("mvis_dev_x", "lion_dev"))
    with pytest.raises(TenancyViolation, match="belongs to tenant 'mvis_dev'"):
        session.flush()


@pytest.mark.parametrize("make", [_var, _conn])
def test_global_row_claiming_a_tenant_is_rejected(session, make):
    # A team-less row is visible to every team, so it must not pose as one.
    from enterprise_utils.tenancy import TenancyViolation

    session.add(make("lion_dev_x", None))
    with pytest.raises(TenancyViolation, match="global"):
        session.flush()


@pytest.mark.parametrize("make", [_var, _conn])
def test_global_row_must_be_explicitly_global(session, make):
    from enterprise_utils.tenancy import TenancyViolation

    session.add(make("shared_thing", None))
    with pytest.raises(TenancyViolation, match="global_"):
        session.flush()
    session.rollback()
    session.add(make("global_proxy", None))
    session.flush()


def test_variable_set_upsert_path_is_guarded(session):
    """Variable.set (REST API path) bypasses flush; the statement hook still checks it."""
    from airflow.models import Variable

    from enterprise_utils.tenancy import TenancyViolation

    Variable.set("lion_dev_upsert_ok", "v", team_name="lion_dev", session=session)
    with pytest.raises(TenancyViolation, match="claims tenant 'lion_dev'"):
        Variable.set("lion_dev_global", "v", session=session)
    with pytest.raises(TenancyViolation, match="belongs to tenant 'mvis_dev'"):
        Variable.set("mvis_dev_x", "v", team_name="lion_dev", session=session)
