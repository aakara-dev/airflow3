"""Tenant scratch space (logs account, container "scratch", prefix "{tenant}/").

Azure ABAC already limits each tenant identity to its own prefix; these helpers
build names that stay inside it so callers fail fast instead of getting 403s.
Blobs older than the platform retention (default 7 days) are deleted.
"""

from __future__ import annotations

import os
import posixpath

from enterprise_utils import tenancy
from enterprise_utils.azure.identity import get_credential


def scratch_blob_name(relative: str, tenant: str | None = None) -> str:
    tenant = tenant or tenancy.current_tenant().name
    norm = posixpath.normpath(relative or ".")
    if not relative or relative.startswith("/") or norm.startswith("..") or norm == ".":
        raise tenancy.TenancyViolation(
            f"scratch path {relative!r} must be a relative path inside the tenant prefix"
        )
    return f"{tenant}/{norm}"


def _scratch_container():
    from azure.storage.blob import ContainerClient

    return ContainerClient.from_container_url(os.environ["BEDROCK3_SCRATCH_URL"], credential=get_credential())


def upload_scratch(relative: str, data: bytes, tenant: str | None = None) -> str:
    name = scratch_blob_name(relative, tenant)
    _scratch_container().upload_blob(name=name, data=data, overwrite=True)
    return name


def download_scratch(relative: str, tenant: str | None = None) -> bytes:
    return _scratch_container().download_blob(scratch_blob_name(relative, tenant)).readall()


def scratch_abfss_url(relative: str, tenant: str | None = None) -> str:
    """abfss:// URL of a scratch path, e.g. for Spark/Databricks jobs."""
    from urllib.parse import urlparse

    u = urlparse(os.environ["BEDROCK3_SCRATCH_URL"])  # https://<acct>.blob.core.windows.net/scratch
    account = u.netloc.split(".")[0]
    container = u.path.strip("/")
    return f"abfss://{container}@{account}.dfs.core.windows.net/{scratch_blob_name(relative, tenant)}"


def adls_client(account_url: str):
    """DataLakeServiceClient for an ADLS Gen2 account the tenant identity has access to."""
    from azure.storage.filedatalake import DataLakeServiceClient

    return DataLakeServiceClient(account_url=account_url, credential=get_credential())
