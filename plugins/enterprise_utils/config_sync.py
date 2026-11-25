"""Apply each tenant's declarative Variables/Connections to the metadata DB.

Team CI uploads ``team-config/{tenant}/variables.yaml`` and
``connections.yaml``; this job (CronJob airflow-config-sync, platform identity)
writes them with ``team_name={tenant}``. The tenant comes from the storage path,
never from the payload, and every key must carry the ``{tenant}_`` prefix.
Secret values are referenced by name and resolved from the team's own Key Vault.

variables.yaml                       connections.yaml
  lion_dev_threshold: "10"             lion_dev_oracle:
  lion_dev_cfg:                          conn_type: oracle
    value: {"a": 1}                      host: ora.internal
    description: thresholds              port: 1521
  lion_dev_token:                        login: etl
    kv_secret: api-token                 password_kv_secret: oracle-pw
                                         extra: {"service_name": "ORCL"}

Entries this job created carry a marker in their description; removing them
from the file deletes them. Entries created any other way are left alone.

Run:  python -m enterprise_utils.config_sync
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Callable
from dataclasses import dataclass, field

import yaml

from enterprise_utils import tenancy

log = logging.getLogger(__name__)

MARKER = "[managed-by:bedrock3-config-sync]"
_VAR_KEYS = {"value", "description", "kv_secret"}
_CONN_FIELDS = ("conn_type", "host", "login", "port", "schema", "description")

SecretResolver = Callable[[str, str], str]  # (tenant, secret_name) -> value


@dataclass
class Report:
    tenant: str
    applied: list[str] = field(default_factory=list)
    pruned: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _described(description: str | None) -> str:
    return f"{description} {MARKER}".strip() if description else MARKER


def _variable_value(tenant: str, spec, resolve: SecretResolver) -> tuple[str, str | None]:
    if isinstance(spec, dict) and spec and set(spec) <= _VAR_KEYS:
        description = spec.get("description")
        if "kv_secret" in spec:
            return resolve(tenant, spec["kv_secret"]), description
        value = spec.get("value")
    else:
        value, description = spec, None
    if isinstance(value, dict | list):
        return json.dumps(value), description
    return ("" if value is None else str(value)), description


def _load(text: str, what: str) -> dict:
    data = yaml.safe_load(text or "") or {}
    if not isinstance(data, dict):
        raise ValueError(f"{what} must be a mapping of key -> definition")
    return data


def apply_tenant(tenant: str, variables_yaml: str, connections_yaml: str, resolve: SecretResolver) -> Report:
    from airflow.models import Connection, Variable
    from airflow.utils.session import create_session

    tenancy.parse_tenant(tenant)
    report = Report(tenant)
    try:
        variables = _load(variables_yaml, "variables.yaml")
        connections = _load(connections_yaml, "connections.yaml")
    except (yaml.YAMLError, ValueError) as exc:
        report.errors.append(str(exc))
        return report  # never prune on an unreadable file

    with create_session() as session:
        # --- variables ---
        for key, spec in variables.items():
            try:
                tenancy.require_owned(str(key), tenant, "variable")
                value, description = _variable_value(tenant, spec, resolve)
                row = session.query(Variable).filter(Variable.key == key).one_or_none()
                if row is None:
                    row = Variable(key=key, val=value, description=_described(description), team_name=tenant)
                    session.add(row)
                elif row.team_name != tenant:
                    raise tenancy.TenancyViolation(f"variable {key!r} exists for team {row.team_name!r}")
                else:
                    row.set_val(value)
                    row.description = _described(description)
                report.applied.append(f"variable:{key}")
            except Exception as exc:  # report per entry, keep going
                report.errors.append(f"variable {key!r}: {exc}")

        # --- connections ---
        for conn_id, spec in connections.items():
            try:
                tenancy.require_owned(str(conn_id), tenant, "conn_id")
                if not isinstance(spec, dict) or "conn_type" not in spec:
                    raise ValueError("needs at least conn_type")
                password = spec.get("password")
                if "password_kv_secret" in spec:
                    password = resolve(tenant, spec["password_kv_secret"])
                extra = spec.get("extra")
                row = session.query(Connection).filter(Connection.conn_id == conn_id).one_or_none()
                if row is None:
                    row = Connection(conn_id=conn_id, conn_type=spec["conn_type"], team_name=tenant)
                    session.add(row)
                elif row.team_name != tenant:
                    raise tenancy.TenancyViolation(
                        f"connection {conn_id!r} exists for team {row.team_name!r}"
                    )
                for f in _CONN_FIELDS:
                    if f != "description":
                        setattr(row, f, spec.get(f))
                row.description = _described(spec.get("description"))
                row.set_password(password)
                row.set_extra(json.dumps(extra) if isinstance(extra, dict) else extra)
                report.applied.append(f"connection:{conn_id}")
            except Exception as exc:
                report.errors.append(f"connection {conn_id!r}: {exc}")

        # --- prune what we manage and the file no longer lists ---
        for model, key_attr, wanted in ((Variable, "key", variables), (Connection, "conn_id", connections)):
            managed = (
                session.query(model)
                .filter(model.team_name == tenant, model.description.like(f"%{MARKER}"))
                .all()
            )
            for row in managed:
                if getattr(row, key_attr) not in wanted:
                    report.pruned.append(f"{model.__tablename__}:{getattr(row, key_attr)}")
                    session.delete(row)

    return report


# --- runtime wiring (Azure) -----------------------------------------------------


def _blob_text(container, name: str) -> str:
    from azure.core.exceptions import ResourceNotFoundError

    try:
        return container.download_blob(name).readall().decode("utf-8")
    except ResourceNotFoundError:
        return ""


def main() -> int:
    import os

    from azure.keyvault.secrets import SecretClient
    from azure.storage.blob import ContainerClient

    from enterprise_utils.azure.identity import get_credential

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    credential = get_credential()
    container = ContainerClient.from_container_url(
        os.environ["BEDROCK3_TEAM_CONFIG_URL"], credential=credential
    )
    tenants = tenancy.load_tenants()

    def resolve(tenant: str, name: str) -> str:
        vault = tenants[tenant].team_vault_uri
        return SecretClient(vault_url=vault, credential=credential).get_secret(name).value

    failed = False
    for tenant in sorted(tenants):
        try:
            report = apply_tenant(
                tenant,
                _blob_text(container, f"{tenant}/variables.yaml"),
                _blob_text(container, f"{tenant}/connections.yaml"),
                resolve,
            )
        except Exception:
            log.exception("tenant %s: sync aborted, nothing pruned", tenant)
            failed = True
            continue
        log.info(
            "tenant %s: applied=%d pruned=%d errors=%d",
            tenant,
            len(report.applied),
            len(report.pruned),
            len(report.errors),
        )
        for err in report.errors:
            log.error("tenant %s: %s", tenant, err)
        failed |= bool(report.errors)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
