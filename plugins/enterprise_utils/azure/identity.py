"""Managed identity / workload identity credentials and raw tokens."""

from __future__ import annotations

import functools


@functools.cache
def get_credential():
    """Credential for the pod's identity.

    In a tenant pod that is the tenant's user-assigned identity (AZURE_CLIENT_ID
    and the federated token are injected by the workload identity webhook);
    locally it falls back to the Azure CLI login.
    """
    from azure.identity import DefaultAzureCredential

    return DefaultAzureCredential(exclude_interactive_browser_credential=True)


def get_token(scope: str) -> str:
    """Bearer token for ``scope``, e.g. ``https://management.azure.com/.default``."""
    return get_credential().get_token(scope).token
