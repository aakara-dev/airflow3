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

    assert am.is_authorized_team(method="GET", user=_user("Admin"), details=TeamDetails(name="mvis_dev")) is True


def test_no_team_details_means_no_membership(am):
    assert am.is_authorized_team(method="GET", user=_user("lion_dev_user"), details=None) is False


def test_it_is_still_the_fab_auth_manager():
    from airflow.providers.fab.auth_manager.fab_auth_manager import FabAuthManager

    from enterprise_utils.auth_manager import BedrockFabAuthManager

    assert issubclass(BedrockFabAuthManager, FabAuthManager)
