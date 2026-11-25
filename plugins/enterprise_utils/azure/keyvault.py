"""Key Vault access for teams that bring their own vault.

The platform provisions no team vaults (team secrets are Airflow connections,
see enterprise_utils.secrets). A team that owns a vault elsewhere grants its
team identity "Key Vault Secrets User" on it and passes the vault URL here.
"""

from __future__ import annotations

import functools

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
