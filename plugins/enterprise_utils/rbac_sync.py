"""Create/refresh the FAB role "{tenant}_user" for every tenant.

The role is FAB's Viewer+User permission set minus everything global: no
blanket DAG access (per-DAG access arrives through dag.access_control set by
the cluster policy), and nothing on Variables, Connections, Pools,
Configurations or the Admin menu, because FAB cannot scope those per team.
Drift (permissions added by hand) is removed on every run.

Run by the migrate Job:  python -m enterprise_utils.rbac_sync
"""

from __future__ import annotations

import json
import logging
import os

from enterprise_utils import tenancy

log = logging.getLogger(__name__)

# (action, resource) pairs removed from FAB's Viewer+User sets.
EXCLUDED = {
    ("can_read", "DAGs"),
    ("can_edit", "DAGs"),
    ("can_delete", "DAGs"),
    ("can_read", "Pools"),
    ("can_read", "Cluster Activity"),
    ("menu_access", "Cluster Activity"),
    ("can_read", "Jobs"),
    ("menu_access", "Jobs"),
    ("can_create", "Assets"),
}


def tenant_permissions(sm) -> set[tuple[str, str]]:
    base = {(a, r) for a, r in sm.VIEWER_PERMISSIONS + sm.USER_PERMISSIONS}
    return base - EXCLUDED


def sync(sm, tenants: list[str]) -> None:
    wanted = tenant_permissions(sm)
    for tenant in tenants:
        tenancy.parse_tenant(tenant)  # refuse anything that is not a tenant name
        role_name = f"{tenant}_user"
        role = sm.find_role(role_name) or sm.add_role(role_name)

        current = {(p.action.name, p.resource.name): p for p in role.permissions}
        # Per-DAG permissions ("DAG:<id>") are owned by the dag-processor's access_control sync.
        managed = {k: p for k, p in current.items() if not k[1].startswith("DAG:")}

        for action, resource in sorted(wanted - managed.keys()):
            sm.add_permission_to_role(role, sm.create_permission(action, resource))
        for key in sorted(managed.keys() - wanted):
            sm.remove_permission_from_role(role, managed[key])
        log.info("role %s: +%d -%d", role_name, len(wanted - managed.keys()), len(managed.keys() - wanted))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    from airflow.providers.fab.www.security_appless import ApplessAirflowSecurityManager
    from airflow.utils.session import create_session

    with open(os.environ.get("BEDROCK3_TENANTS_FILE", tenancy.DEFAULT_TENANTS_FILE), encoding="utf-8") as fh:
        tenants = sorted(json.load(fh))
    with create_session() as session:
        sync(ApplessAirflowSecurityManager(session=session), tenants)


if __name__ == "__main__":
    main()
