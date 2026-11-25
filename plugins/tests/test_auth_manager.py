"""FAB auth manager made multi-team compatible (team membership via tenant roles)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest


def _user(*roles):
    return SimpleNamespace(roles=[SimpleNamespace(name=r) for r in roles])


@pytest.fixture
def am():
    from enterprise_utils.auth_manager import BedrockFabAuthManager

    return BedrockFabAuthManager()


def test_teams_are_the_tenants(am):
    assert am._get_teams() == {"lion_dev", "mvis_dev"}


def test_user_belongs_to_team_of_their_tenant_role(am):
    from airflow.api_fastapi.auth.managers.models.resource_details import TeamDetails

    user = _user("Public", "lion_dev_user")
    assert am.is_authorized_team(method="GET", user=user, details=TeamDetails(name="lion_dev")) is True
    assert am.is_authorized_team(method="GET", user=user, details=TeamDetails(name="mvis_dev")) is False


def test_admin_belongs_to_every_team(am):
    from airflow.api_fastapi.auth.managers.models.resource_details import TeamDetails

    assert (
        am.is_authorized_team(method="GET", user=_user("Admin"), details=TeamDetails(name="mvis_dev")) is True
    )


def test_no_team_details_means_no_membership(am):
    assert am.is_authorized_team(method="GET", user=_user("lion_dev_user"), details=None) is False


def test_it_is_still_the_fab_auth_manager():
    from airflow.providers.fab.auth_manager.fab_auth_manager import FabAuthManager

    from enterprise_utils.auth_manager import BedrockFabAuthManager

    assert issubclass(BedrockFabAuthManager, FabAuthManager)


# --- per-team API users ---------------------------------------------------------------


def test_api_user_is_member_of_its_teams_tenants_only(am):
    from airflow.api_fastapi.auth.managers.models.resource_details import TeamDetails

    user = _user("lion_api")
    assert am.is_authorized_team(method="GET", user=user, details=TeamDetails(name="lion_dev")) is True
    assert am.is_authorized_team(method="GET", user=user, details=TeamDetails(name="mvis_dev")) is False


@pytest.mark.parametrize(
    ("method", "resource_id", "team", "allowed"),
    [
        ("PUT", "lion_dev_pg", "lion_dev", True),
        ("POST", "lion_dev_pg", None, True),  # bulk create of a new row: existing team unknown
        ("POST", None, "lion_dev", True),  # single create naming its team
        ("GET", None, None, True),  # list call; items are filtered one by one
        ("POST", None, None, False),  # create without team -> global row
        ("PUT", "mvis_dev_pg", "mvis_dev", False),
        ("PUT", "lion_dev_pg", "mvis_dev", False),  # moving a row into another team
        ("PUT", "mvis_dev_pg", None, False),
        ("GET", "global_smtp", None, False),
        ("PUT", "default_pool_lion_dev", "lion_dev", True),
        ("PUT", "default_pool", None, False),
    ],
)
def test_api_user_scope(am, method, resource_id, team, allowed):
    assert am._api_allows(_user("lion_api"), method, resource_id, team) is allowed


@pytest.mark.parametrize("roles", [("Admin", "lion_api"), ("lion_dev_user",), ("Viewer",)])
def test_non_api_users_are_left_to_fab(am, roles):
    assert am._api_tenants(_user(*roles)) is None
    assert am._api_allows(_user(*roles), "PUT", "mvis_dev_pg", "mvis_dev") is True


def test_resource_checks_combine_fab_permission_and_api_scope(am, monkeypatch):
    from airflow.api_fastapi.auth.managers.models.resource_details import (
        ConnectionDetails,
        PoolDetails,
        VariableDetails,
    )
    from airflow.providers.fab.auth_manager.fab_auth_manager import FabAuthManager

    monkeypatch.setattr(FabAuthManager, "_is_authorized", lambda self, **kw: True)
    user = _user("lion_api")
    assert am.is_authorized_connection(
        method="PUT", user=user, details=ConnectionDetails("lion_dev_a", "lion_dev")
    )
    assert not am.is_authorized_connection(
        method="PUT", user=user, details=ConnectionDetails("mvis_dev_a", "mvis_dev")
    )
    assert am.is_authorized_variable(
        method="GET", user=user, details=VariableDetails("lion_dev_v", "lion_dev")
    )
    assert not am.is_authorized_variable(
        method="GET", user=user, details=VariableDetails("mvis_dev_v", "mvis_dev")
    )
    assert not am.is_authorized_pool(method="PUT", user=user, details=PoolDetails("mvis_dev_p", "mvis_dev"))

    monkeypatch.setattr(FabAuthManager, "_is_authorized", lambda self, **kw: False)
    assert not am.is_authorized_connection(
        method="PUT", user=user, details=ConnectionDetails("lion_dev_a", "lion_dev")
    )
