"""Key Vault access. Tenants read only their own team vault (RBAC enforced by Azure)."""

from __future__ import annotations

import functools

from enterprise_utils import tenancy
from enterprise_utils.azure.identity import get_credential


@functools.cache
def _client(vault_url: str):
    from azure.keyvault.secrets import SecretClient

    return SecretClient(vault_url=vault_url, credential=get_credential())


def get_secret(vault_url: str, name: str) -> str | None:
    """Secret value, or None if it does not exist."""
    from azure.core.exceptions import ResourceNotFoundError

    try:
        return _client(vault_url).get_secret(name).value
    except ResourceNotFoundError:
        return None


def get_team_secret(tenant: str, name: str) -> str | None:
    """Secret from the team vault of ``tenant`` (see tenants.json)."""
    vault = tenancy.get_tenant(tenant).team_vault_uri
    if not vault:
        raise tenancy.TenancyViolation(f"tenant {tenant!r} has no team vault configured")
    return get_secret(vault, name)


def set_team_secret(tenant: str, name: str, value: str) -> None:
    """Write to the team vault (needs Secrets Officer, i.e. a team member's identity, not a tenant pod)."""
    vault = tenancy.get_tenant(tenant).team_vault_uri
    _client(vault).set_secret(name, value)
