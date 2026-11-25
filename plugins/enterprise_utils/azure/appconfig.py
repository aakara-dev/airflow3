"""Azure App Configuration reads, labelled per tenant by convention.

Note: "App Configuration Data Reader" is store-wide, so labels separate tenants
by convention only. Keep secrets in Airflow connections (enterprise_utils.secrets), not here.
"""

from __future__ import annotations

import functools

from enterprise_utils import tenancy
from enterprise_utils.azure.identity import get_credential


@functools.cache
def _client(endpoint: str):
    from azure.appconfiguration import AzureAppConfigurationClient

    return AzureAppConfigurationClient(base_url=endpoint, credential=get_credential())


def get_setting(endpoint: str, key: str, label: str | None = None) -> str | None:
    label = label or tenancy.current_tenant().name
    setting = _client(endpoint).get_configuration_setting(key=key, label=label)
    return setting.value if setting else None
