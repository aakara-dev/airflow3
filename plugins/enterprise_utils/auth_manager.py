"""FAB auth manager made compatible with Airflow multi-team mode, plus per-team API users.

Airflow 3.4's FabAuthManager does not implement the multi-team hooks
(``_get_teams``, ``is_authorized_team``), so the api-server refuses to start
with ``[core] multi_team = True``. This subclass maps teams onto the Bedrock3
role model: tenant T is an Airflow team, and a user belongs to it when they hold
the FAB role ``T_user`` (granted from their Entra group at login) or ``Admin``.

API users: each team has one FAB user/role ``{team}_api`` (see rbac_sync) with
Connections/Variables/Pools permissions. FAB cannot scope those per team, so
for a ``{team}_api`` user this class additionally requires that
  * the id carries one of the team's tenant prefixes (``lion_dev_*``, ``lion_uat_*``,
    or the team default pool ``default_pool_{tenant}``), and
  * the team_name, when known, is one of the team's tenants; a request naming
    no id must name one of those tenants (creating a global row is refused),
and lists are filtered item by item instead of FAB's "everything".

Configure with:
  AIRFLOW__CORE__AUTH_MANAGER=enterprise_utils.auth_manager.BedrockFabAuthManager
"""

from __future__ import annotations

from airflow.api_fastapi.auth.managers.base_auth_manager import BaseAuthManager
from airflow.providers.fab.auth_manager.fab_auth_manager import FabAuthManager

from enterprise_utils import tenancy

ADMIN_ROLE = "Admin"
API_ROLE_SUFFIX = "_api"


def _role_names(user) -> set[str]:
    return {r.name for r in getattr(user, "roles", None) or ()}


def api_role(team: str) -> str:
    return f"{team}{API_ROLE_SUFFIX}"


class BedrockFabAuthManager(FabAuthManager):
    def _get_teams(self) -> set[str]:
        return set(tenancy.load_tenants())

    # --- team membership ---------------------------------------------------------

    def _api_tenants(self, user) -> set[str] | None:
        """Tenants a ``{team}_api`` user may manage; None for every other user (incl. Admin)."""
        roles = _role_names(user)
        if ADMIN_ROLE in roles:
            return None
        teams = {name[: -len(API_ROLE_SUFFIX)] for name in roles if name.endswith(API_ROLE_SUFFIX)}
        if not teams:
            return None
        return {t for t, v in tenancy.load_tenants().items() if v.team in teams}

    def is_authorized_team(self, *, method, user, details=None) -> bool:
        team = getattr(details, "name", None)
        if not team:
            return False
        roles = _role_names(user)
        if ADMIN_ROLE in roles or f"{team}_user" in roles:
            return True
        return team in (self._api_tenants(user) or ())

    # --- Connections / Variables / Pools for API users --------------------------------

    def _api_allows(self, user, method, resource_id: str | None, team_name: str | None) -> bool:
        """Extra check for API users; True for everyone else (FAB decides alone)."""
        tenants = self._api_tenants(user)
        if tenants is None:
            return True
        if team_name is not None and team_name not in tenants:
            return False
        if resource_id is None:
            # Collection call: listing is filtered per item; a create must name a team.
            return team_name is not None or method == "GET"
        return any(
            tenancy.is_owned_by(resource_id, t) or resource_id == tenancy.parse_tenant(t).default_pool
            for t in tenants
        )

    def is_authorized_connection(self, *, method, user, details=None) -> bool:
        return super().is_authorized_connection(
            method=method, user=user, details=details
        ) and self._api_allows(
            user, method, getattr(details, "conn_id", None), getattr(details, "team_name", None)
        )

    def is_authorized_variable(self, *, method, user, details=None) -> bool:
        return super().is_authorized_variable(method=method, user=user, details=details) and self._api_allows(
            user, method, getattr(details, "key", None), getattr(details, "team_name", None)
        )

    def is_authorized_pool(self, *, method, user, details=None) -> bool:
        return super().is_authorized_pool(method=method, user=user, details=details) and self._api_allows(
            user, method, getattr(details, "name", None), getattr(details, "team_name", None)
        )

    # FAB returns every row for these lists; API users get the base per-item filter,
    # which goes through the is_authorized_* checks above.

    def get_authorized_connections(self, *, user, method="GET", **kwargs) -> set[str]:
        if self._api_tenants(user) is None:
            return super().get_authorized_connections(user=user, method=method, **kwargs)
        return BaseAuthManager.get_authorized_connections(self, user=user, method=method, **kwargs)

    def get_authorized_variables(self, *, user, method="GET", **kwargs) -> set[str]:
        if self._api_tenants(user) is None:
            return super().get_authorized_variables(user=user, method=method, **kwargs)
        return BaseAuthManager.get_authorized_variables(self, user=user, method=method, **kwargs)

    def get_authorized_pools(self, *, user, method="GET", **kwargs) -> set[str]:
        if self._api_tenants(user) is None:
            return super().get_authorized_pools(user=user, method=method, **kwargs)
        return BaseAuthManager.get_authorized_pools(self, user=user, method=method, **kwargs)
