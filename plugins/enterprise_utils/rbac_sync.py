"""Create/refresh the FAB role "{tenant}_user" for every tenant, and the API
user/role "{team}_api" for every team.

The role is FAB's Viewer+User permission set minus everything global: no
blanket DAG access (per-DAG access arrives through dag.access_control set by
the cluster policy), and nothing on Variables, Connections, Pools,
Configurations or the Admin menu, because FAB cannot scope those per team.
Drift (permissions added by hand) is removed on every run.

"{team}_api" may create/read/edit/delete Connections, Variables and Pools; the
auth manager narrows that to the team's own tenant prefixes. Its password comes
from the platform Key Vault (Terraform-generated, CSI-mounted into the migrate
Job as $BEDROCK3_API_PASSWORD_DIR/api_password_{team}); the team CI identity
may read that one secret. The user is re-asserted on every run: active, only
its API role, current password.

Run by the migrate Job:  python -m enterprise_utils.rbac_sync
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from enterprise_utils import tenancy
from enterprise_utils.auth_manager import api_role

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


API_RESOURCES = ("Connections", "Variables", "Pools")
API_PERMISSIONS = {
    (action, resource)
    for resource in API_RESOURCES
    for action in ("can_read", "can_create", "can_edit", "can_delete")
} | {("can_read", "Website")}
DEFAULT_SECRETS_MOUNT = "/mnt/secrets"


def tenant_permissions(sm) -> set[tuple[str, str]]:
    base = {(a, r) for a, r in sm.VIEWER_PERMISSIONS + sm.USER_PERMISSIONS}
    return base - EXCLUDED


def _sync_role(sm, role_name: str, wanted: set[tuple[str, str]]):
    role = sm.find_role(role_name) or sm.add_role(role_name)
    current = {(p.action.name, p.resource.name): p for p in role.permissions}
    # Per-DAG permissions ("DAG:<id>") are owned by the dag-processor's access_control sync.
    managed = {k: p for k, p in current.items() if not k[1].startswith("DAG:")}

    for action, resource in sorted(wanted - managed.keys()):
        sm.add_permission_to_role(role, sm.create_permission(action, resource))
    for key in sorted(managed.keys() - wanted):
        sm.remove_permission_from_role(role, managed[key])
    log.info("role %s: +%d -%d", role_name, len(wanted - managed.keys()), len(managed.keys() - wanted))
    return role


def sync(sm, tenants: list[str]) -> None:
    wanted = tenant_permissions(sm)
    for tenant in tenants:
        tenancy.parse_tenant(tenant)  # refuse anything that is not a tenant name
        _sync_role(sm, f"{tenant}_user", wanted)


def sync_api_users(sm, passwords: dict[str, str]) -> None:
    """One API role + user per team; ``passwords`` maps team -> password."""
    from werkzeug.security import check_password_hash, generate_password_hash

    for team, password in sorted(passwords.items()):
        if not tenancy.TEAM_RE.match(team):
            raise tenancy.TenancyViolation(f"{team!r} is not a valid team name")
        if not password:
            raise ValueError(f"empty API password for team {team!r}")
        name = api_role(team)
        role = _sync_role(sm, name, API_PERMISSIONS)
        user = sm.find_user(username=name)
        if user is None:
            sm.add_user(
                username=name,
                first_name=team,
                last_name="api",
                email=f"{name}@bedrock3.invalid",
                role=role,
                hashed_password=generate_password_hash(password, method="scrypt"),
            )
            log.info("api user %s: created", name)
            continue
        changed = False
        if not user.active or [r.name for r in user.roles] != [name]:
            user.active, user.roles, changed = True, [role], True
        if not user.password or not check_password_hash(user.password, password):
            user.password, changed = generate_password_hash(password, method="scrypt"), True
        if changed:
            sm.update_user(user)
        log.info("api user %s: %s", name, "updated" if changed else "unchanged")


def read_api_passwords(teams: set[str], directory: str | None = None) -> dict[str, str]:
    base = Path(directory or os.environ.get("BEDROCK3_API_PASSWORD_DIR", DEFAULT_SECRETS_MOUNT))
    return {team: (base / f"api_password_{team}").read_text(encoding="utf-8").strip() for team in teams}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    from airflow.providers.fab.www.security_appless import ApplessAirflowSecurityManager
    from airflow.utils.session import create_session

    with open(os.environ.get("BEDROCK3_TENANTS_FILE", tenancy.DEFAULT_TENANTS_FILE), encoding="utf-8") as fh:
        tenants = sorted(json.load(fh))
    passwords = read_api_passwords({tenancy.parse_tenant(t).team for t in tenants})
    with create_session() as session:
        sm = ApplessAirflowSecurityManager(session=session)
        sync(sm, tenants)
        sync_api_users(sm, passwords)


if __name__ == "__main__":
    main()
