"""FAB auth manager made compatible with Airflow multi-team mode.

Airflow 3.4's FabAuthManager does not implement the multi-team hooks
(``_get_teams``, ``is_authorized_team``), so the api-server refuses to start
with ``[core] multi_team = True``. This subclass maps teams onto the Bedrock3
role model: tenant T is an Airflow team, and a user belongs to it when they hold
the FAB role ``T_user`` (granted from their Entra group at login) or ``Admin``.

Configure with:
  AIRFLOW__CORE__AUTH_MANAGER=enterprise_utils.auth_manager.BedrockFabAuthManager
"""

from __future__ import annotations

from airflow.providers.fab.auth_manager.fab_auth_manager import FabAuthManager

from enterprise_utils import tenancy

ADMIN_ROLE = "Admin"


class BedrockFabAuthManager(FabAuthManager):
    def _get_teams(self) -> set[str]:
        return set(tenancy.load_tenants())

    def is_authorized_team(self, *, method, user, details=None) -> bool:
        team = getattr(details, "name", None)
        if not team:
            return False
        roles = {r.name for r in getattr(user, "roles", None) or ()}
        return ADMIN_ROLE in roles or f"{team}_user" in roles
