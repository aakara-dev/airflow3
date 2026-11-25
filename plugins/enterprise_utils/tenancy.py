"""Tenant naming rules shared by cluster policies, platform jobs and helpers.

A tenant is ``{team}_{env}`` (e.g. ``lion_dev``). It is at once the Airflow
team, the DAG bundle name, the storage prefix, and the mandatory prefix of every
dag_id, conn_id, variable key and pool the team owns.
"""

from __future__ import annotations

import functools
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

ENVS = ("dev", "uat", "intg", "prod")
_TEAM = r"[a-z][a-z0-9]{1,14}"
_ENV = "|".join(ENVS)
TENANT_RE = re.compile(rf"^(?P<team>{_TEAM})_(?P<env>{_ENV})$")
# Anything that *claims* a tenant: "<team>_<env>_..."
CLAIM_RE = re.compile(rf"^(?P<tenant>{_TEAM}_(?:{_ENV}))_")

DEFAULT_TENANTS_FILE = "/opt/airflow/platform/tenants.json"


class TenancyViolation(ValueError):
    """A resource name breaks the tenant prefix rules."""


@dataclass(frozen=True)
class Tenant:
    team: str
    env: str
    team_vault_uri: str | None = None
    notifications: dict[str, Any] = field(default_factory=dict, compare=False, hash=False)

    @property
    def name(self) -> str:
        return f"{self.team}_{self.env}"

    @property
    def prefix(self) -> str:
        return f"{self.name}_"

    @property
    def k8s_name(self) -> str:
        return f"{self.team}-{self.env}"

    @property
    def service_account(self) -> str:
        return f"airflow-{self.k8s_name}"

    @property
    def default_pool(self) -> str:
        # Same name Airflow gives a team's default pool (Pool.get_default_team_pool_name).
        return f"default_pool_{self.name}"


def is_tenant(name: str | None) -> bool:
    return bool(name) and TENANT_RE.match(name) is not None


def parse_tenant(name: str) -> Tenant:
    m = TENANT_RE.match(name or "")
    if not m:
        raise TenancyViolation(f"{name!r} is not a valid tenant name ({{team}}_{{env}})")
    return Tenant(team=m["team"], env=m["env"])


def tenant_of(resource_id: str | None) -> str | None:
    """Tenant a prefixed id claims to belong to (``lion_dev_x`` -> ``lion_dev``)."""
    m = CLAIM_RE.match(resource_id or "")
    return m["tenant"] if m else None


def is_owned_by(resource_id: str | None, tenant: str) -> bool:
    return bool(resource_id) and resource_id.startswith(f"{tenant}_")


def require_owned(resource_id: str | None, tenant: str, kind: str) -> None:
    """Raise unless ``resource_id`` carries the tenant prefix."""
    if is_owned_by(resource_id, tenant):
        return
    owner = tenant_of(resource_id)
    detail = f"belongs to tenant {owner!r}" if owner else "is not tenant-prefixed"
    raise TenancyViolation(f"{kind} {resource_id!r} {detail}; tenant {tenant!r} may only use '{tenant}_*'")


def prefixed(resource_id: str, tenant: str) -> str:
    """Prefix ``resource_id`` for ``tenant``; refuse ids that claim another tenant."""
    if is_owned_by(resource_id, tenant):
        return resource_id
    owner = tenant_of(resource_id)
    if owner:
        raise TenancyViolation(
            f"{resource_id!r} claims tenant {owner!r} but was loaded from tenant {tenant!r}"
        )
    return f"{tenant}_{resource_id}"


@functools.cache
def load_tenants(path: str | None = None) -> dict[str, Tenant]:
    """Tenant metadata rendered by Terraform into tenants.json (no secrets)."""
    path = path or os.environ.get("BEDROCK3_TENANTS_FILE", DEFAULT_TENANTS_FILE)
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        return {}
    return {
        name: Tenant(
            team=v["team"],
            env=v["env"],
            team_vault_uri=v.get("team_vault_uri"),
            notifications=v.get("notifications") or {},
        )
        for name, v in raw.items()
    }


def get_tenant(name: str) -> Tenant:
    """Tenant with runtime metadata, falling back to name-only parsing."""
    return load_tenants().get(name) or parse_tenant(name)


def current_tenant() -> Tenant:
    """Tenant of the running process (dag-processor, triggerer or task pod)."""
    name = os.environ.get("BEDROCK3_TENANT")
    if not name:
        raise TenancyViolation("BEDROCK3_TENANT is not set; not running in a tenant pod")
    return get_tenant(name)
