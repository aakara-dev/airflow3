"""FAB roles per tenant, and the policy -> access_control -> FAB permission path."""

from __future__ import annotations

import pytest


@pytest.fixture
def sm(airflow_db):
    from airflow.providers.fab.www.security_appless import ApplessAirflowSecurityManager
    from airflow.utils.session import create_session

    with create_session() as s:
        yield ApplessAirflowSecurityManager(session=s)


def _perms(sm, role_name):
    role = sm.find_role(role_name)
    assert role is not None, f"role {role_name} missing"
    return {(p.action.name, p.resource.name) for p in role.permissions}


def test_sync_creates_one_role_per_tenant(sm):
    from enterprise_utils import rbac_sync

    rbac_sync.sync(sm, ["lion_dev", "mvis_dev"])
    assert sm.find_role("lion_dev_user") and sm.find_role("mvis_dev_user")


def test_tenant_role_has_no_global_dag_or_admin_access(sm):
    from enterprise_utils import rbac_sync

    rbac_sync.sync(sm, ["lion_dev"])
    perms = _perms(sm, "lion_dev_user")
    for forbidden in [
        ("can_read", "DAGs"),
        ("can_edit", "DAGs"),
        ("can_delete", "DAGs"),
        ("can_read", "Variables"),
        ("can_read", "Connections"),
        ("can_read", "Pools"),
        ("can_read", "Configurations"),
        ("menu_access", "Admin"),
    ]:
        assert forbidden not in perms, forbidden


def test_tenant_role_can_operate_its_runs_and_see_logs(sm):
    from enterprise_utils import rbac_sync

    rbac_sync.sync(sm, ["lion_dev"])
    perms = _perms(sm, "lion_dev_user")
    assert {
        ("can_read", "Website"),
        ("can_create", "DAG Runs"),
        ("can_read", "Task Logs"),
        ("can_edit", "Task Instances"),
    } <= perms


def test_sync_is_idempotent_and_removes_drift(sm):
    from enterprise_utils import rbac_sync

    rbac_sync.sync(sm, ["lion_dev"])
    role = sm.find_role("lion_dev_user")
    sm.add_permission_to_role(role, sm.create_permission("can_read", "Variables"))
    rbac_sync.sync(sm, ["lion_dev"])
    assert ("can_read", "Variables") not in _perms(sm, "lion_dev_user")


def test_policy_access_control_becomes_per_dag_fab_permission(sm, parse):
    """dag_policy output, synced the way the dag-processor does, grants only the tenant role."""
    from enterprise_utils import rbac_sync

    rbac_sync.sync(sm, ["lion_dev", "mvis_dev"])
    src = (
        "import pendulum\nfrom airflow.sdk import DAG\n"
        "from airflow.providers.standard.operators.empty import EmptyOperator\n"
        "with DAG('dag1', start_date=pendulum.datetime(2026,1,1,tz='UTC'), schedule=None):\n"
        "    EmptyOperator(task_id='t')\n"
    )
    dag = parse("lion_dev", src).dags["lion_dev_dag1"]
    sm.sync_perm_for_dag(dag.dag_id, dag.access_control)
    assert ("can_read", "DAG:lion_dev_dag1") in _perms(sm, "lion_dev_user")
    assert ("can_read", "DAG:lion_dev_dag1") not in _perms(sm, "mvis_dev_user")


# --- per-team API users ---------------------------------------------------------------


def test_api_user_gets_only_connection_variable_pool_permissions(sm):
    from enterprise_utils import rbac_sync

    rbac_sync.sync_api_users(sm, {"lion": "pw1"})
    assert _perms(sm, "lion_api") == rbac_sync.API_PERMISSIONS
    user = sm.find_user(username="lion_api")
    assert user.active and [r.name for r in user.roles] == ["lion_api"]


def test_api_user_password_rotation_and_drift_are_reasserted(sm):
    from werkzeug.security import check_password_hash

    from enterprise_utils import rbac_sync

    rbac_sync.sync_api_users(sm, {"lion": "pw1"})
    user = sm.find_user(username="lion_api")
    user.active = False
    user.roles = [sm.find_role("Admin")]
    sm.update_user(user)

    rbac_sync.sync_api_users(sm, {"lion": "pw2"})
    user = sm.find_user(username="lion_api")
    assert user.active and [r.name for r in user.roles] == ["lion_api"]
    assert check_password_hash(user.password, "pw2") and not check_password_hash(user.password, "pw1")


def test_api_user_sync_refuses_bad_input(sm):
    from enterprise_utils import rbac_sync, tenancy

    with pytest.raises(tenancy.TenancyViolation):
        rbac_sync.sync_api_users(sm, {"Lion_X": "pw"})
    with pytest.raises(ValueError, match="empty"):
        rbac_sync.sync_api_users(sm, {"lion": ""})


def test_api_passwords_are_read_from_the_csi_mount(tmp_path):
    from enterprise_utils import rbac_sync

    (tmp_path / "api_password_lion").write_text("pw-lion\n")
    assert rbac_sync.read_api_passwords({"lion"}, str(tmp_path)) == {"lion": "pw-lion"}
    with pytest.raises(FileNotFoundError):
        rbac_sync.read_api_passwords({"mvis"}, str(tmp_path))
