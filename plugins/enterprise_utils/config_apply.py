"""Apply a tenant's declarative Variables, Connections and Pools through the Airflow REST API.

Runs in the team's CI (platform image) as the team's Airflow API user
``{team}_api``. Every key must carry the ``{tenant}_`` prefix and every row is
written with ``team_name={tenant}``; the api-server enforces the same rule for
that user (enterprise_utils.auth_manager) and the DB guard re-checks on write.

Secrets never live in the repository: any string value may reference a masked,
protected GitLab CI variable as ``${NAME}``, substituted at apply time.

variables.yaml                    connections.yaml                     pools.yaml
  lion_dev_threshold: "10"          lion_dev_oracle:                     lion_dev_heavy:
  lion_dev_cfg:                       conn_type: oracle                    slots: 4
    value: {"a": 1}                   host: ora.internal                   description: big jobs
    description: thresholds           port: 1521
  lion_dev_token: ${API_TOKEN}        login: etl
                                      password: ${ORACLE_PASSWORD}
                                      extra: {"service_name": "ORCL"}

Entries this tool created carry a marker in their description; removing them
from the file deletes them. Entries created any other way are left alone.

  python -m enterprise_utils.config_apply --tenant lion_dev --config config/dev [--dry-run]

Environment: AIRFLOW_API_URL (https://<airflow-host>/), AIRFLOW_API_USER
(default "{team}_api") and either AIRFLOW_API_PASSWORD or, preferably,
AIRFLOW_API_PASSWORD_VAULT + AIRFLOW_API_PASSWORD_SECRET: the password is then
read from the platform Key Vault with the CI's own Azure identity (GitLab OIDC
through AZURE_CLIENT_ID / AZURE_TENANT_ID / AZURE_FEDERATED_TOKEN_FILE), which
may read only its team's secret.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import yaml

from enterprise_utils import tenancy

log = logging.getLogger(__name__)

MARKER = "[managed-by:bedrock3-config-apply]"
_VAR_KEYS = {"value", "description"}
_CONN_FIELDS = ("conn_type", "description", "host", "login", "schema", "port", "password", "extra")
_POOL_FIELDS = ("slots", "description", "include_deferred")
_PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")

# REST resource -> (collection key in list responses, id field in list responses)
RESOURCES = {
    "variables": ("variables", "key"),
    "connections": ("connections", "connection_id"),
    "pools": ("pools", "name"),
}


class Api(Protocol):
    def list(self, resource: str) -> list[dict[str, Any]]: ...
    def bulk(self, resource: str, actions: list[dict[str, Any]]) -> dict[str, Any]: ...
    def create(self, resource: str, entity: dict[str, Any]) -> None: ...
    def update(self, resource: str, key: str, entity: dict[str, Any]) -> None: ...


@dataclass
class Report:
    tenant: str
    applied: list[str] = field(default_factory=list)
    pruned: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _described(description: str | None) -> str:
    return f"{description} {MARKER}".strip() if description else MARKER


def substitute(value: Any, env: Mapping[str, str]) -> Any:
    """Replace ``${NAME}`` in every string of ``value``; a missing NAME is an error."""
    if isinstance(value, str):

        def repl(m: re.Match) -> str:
            if m[1] not in env:
                raise KeyError(f"CI variable {m[1]!r} is not set")
            return env[m[1]]

        return _PLACEHOLDER.sub(repl, value)
    if isinstance(value, dict):
        return {k: substitute(v, env) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, env) for v in value]
    return value


def _load(text: str, what: str) -> dict:
    data = yaml.safe_load(text or "") or {}
    if not isinstance(data, dict):
        raise ValueError(f"{what} must be a mapping of key -> definition")
    return data


def variable_entity(tenant: str, key: str, spec: Any, env: Mapping[str, str]) -> dict[str, Any]:
    tenancy.require_owned(key, tenant, "variable")
    if isinstance(spec, dict) and spec and set(spec) <= _VAR_KEYS:
        value, description = spec.get("value"), spec.get("description")
    else:
        value, description = spec, None
    value = substitute(value, env)
    if isinstance(value, dict | list):
        value = json.dumps(value)
    return {
        "key": key,
        "value": "" if value is None else str(value),
        "description": _described(description),
        "team_name": tenant,
    }


def connection_entity(tenant: str, conn_id: str, spec: Any, env: Mapping[str, str]) -> dict[str, Any]:
    tenancy.require_owned(conn_id, tenant, "conn_id")
    if not isinstance(spec, dict) or "conn_type" not in spec:
        raise ValueError("needs at least conn_type")
    unknown = set(spec) - set(_CONN_FIELDS)
    if unknown:
        raise ValueError(f"unknown fields {sorted(unknown)}")
    spec = substitute(spec, env)
    entity = {"connection_id": conn_id, "team_name": tenant}
    for f in _CONN_FIELDS:
        if f in spec:
            entity[f] = spec[f]
    if isinstance(entity.get("extra"), dict):
        entity["extra"] = json.dumps(entity["extra"])
    entity["description"] = _described(spec.get("description"))
    return entity


def pool_entity(tenant: str, name: str, spec: Any, env: Mapping[str, str]) -> dict[str, Any]:
    tenancy.require_owned(name, tenant, "pool")
    if not isinstance(spec, dict) or not isinstance(spec.get("slots"), int):
        raise ValueError("needs an integer 'slots'")
    unknown = set(spec) - set(_POOL_FIELDS)
    if unknown:
        raise ValueError(f"unknown fields {sorted(unknown)}")
    return {
        "name": name,
        "slots": spec["slots"],
        "description": _described(spec.get("description")),
        "include_deferred": bool(spec.get("include_deferred", False)),
        "team_name": tenant,
    }


_BUILDERS = {"variables": variable_entity, "connections": connection_entity, "pools": pool_entity}


def build(tenant: str, texts: Mapping[str, str], env: Mapping[str, str]) -> tuple[dict, Report]:
    """Validate the YAML files and build REST entities per resource. Nothing is sent."""
    tenancy.parse_tenant(tenant)
    report = Report(tenant)
    entities: dict[str, dict[str, dict]] = {}
    for resource, builder in _BUILDERS.items():
        try:
            data = _load(texts.get(resource, ""), f"{resource}.yaml")
        except (yaml.YAMLError, ValueError) as exc:
            report.errors.append(f"{resource}.yaml: {exc}")
            continue
        entities[resource] = {}
        for key, spec in data.items():
            try:
                entities[resource][str(key)] = builder(tenant, str(key), spec, env)
            except Exception as exc:  # report every bad entry, keep going
                report.errors.append(f"{resource[:-1]} {key!r}: {exc}")
    return entities, report


def _bulk_errors(resource: str, response: Mapping[str, Any]) -> list[str]:
    out = []
    for action, result in (response or {}).items():
        for err in (result or {}).get("errors") or []:
            out.append(f"{resource} {action}: {err}")
    return out


def apply_tenant(tenant: str, texts: Mapping[str, str], env: Mapping[str, str], api: Api) -> Report:
    entities, report = build(tenant, texts, env)
    if report.errors:
        return report  # never write or prune on a partly invalid config

    for resource, (_, id_field) in RESOURCES.items():
        wanted = entities[resource]
        existing = api.list(resource)
        if resource == "variables":
            # Airflow 3.4.0's bulk variable create drops team_name (it would write a
            # global row), so variables go one by one through POST / PATCH, which keep it.
            known = {row[id_field] for row in existing}
            for key, entity in wanted.items():
                try:
                    if key in known:
                        api.update(resource, key, entity)
                    else:
                        api.create(resource, entity)
                    report.applied.append(f"variable:{key}")
                except Exception as exc:
                    report.errors.append(f"variable {key!r}: {exc}")
        elif wanted:
            resp = api.bulk(
                resource,
                [{"action": "create", "action_on_existence": "overwrite", "entities": list(wanted.values())}],
            )
            errors = _bulk_errors(resource, resp)
            report.errors.extend(errors)
            if not errors:
                report.applied.extend(f"{resource[:-1]}:{k}" for k in wanted)

        stale = [
            row[id_field]
            for row in existing
            if row.get("team_name") == tenant
            and (row.get("description") or "").endswith(MARKER)
            and row[id_field] not in wanted
        ]
        if stale:
            resp = api.bulk(
                resource, [{"action": "delete", "action_on_non_existence": "skip", "entities": stale}]
            )
            errors = _bulk_errors(resource, resp)
            report.errors.extend(errors)
            if not errors:
                report.pruned.extend(f"{resource[:-1]}:{k}" for k in stale)
    return report


# --- HTTP client --------------------------------------------------------------------


class RestApi:
    """Minimal Airflow 3 REST client authenticated as a FAB user (POST /auth/token)."""

    def __init__(self, base_url: str, username: str, password: str, timeout: float = 30):
        import requests

        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        resp = self.session.post(
            f"{self.base}/auth/token", json={"username": username, "password": password}, timeout=timeout
        )
        resp.raise_for_status()
        self.session.headers["Authorization"] = f"Bearer {resp.json()['access_token']}"

    def list(self, resource: str) -> list[dict[str, Any]]:
        key, _ = RESOURCES[resource]
        rows: list[dict[str, Any]] = []
        while True:
            resp = self.session.get(
                f"{self.base}/api/v2/{resource}",
                params={"limit": 100, "offset": len(rows)},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            body = resp.json()
            page = body.get(key) or []
            rows.extend(page)
            if not page or len(rows) >= body.get("total_entries", 0):
                return rows

    def bulk(self, resource: str, actions: list[dict[str, Any]]) -> dict[str, Any]:
        resp = self.session.patch(
            f"{self.base}/api/v2/{resource}", json={"actions": actions}, timeout=self.timeout
        )
        resp.raise_for_status()
        return resp.json()

    def create(self, resource: str, entity: dict[str, Any]) -> None:
        resp = self.session.post(f"{self.base}/api/v2/{resource}", json=entity, timeout=self.timeout)
        _raise_with_detail(resp)

    def update(self, resource: str, key: str, entity: dict[str, Any]) -> None:
        from urllib.parse import quote

        resp = self.session.patch(
            f"{self.base}/api/v2/{resource}/{quote(key, safe='')}", json=entity, timeout=self.timeout
        )
        _raise_with_detail(resp)


def _raise_with_detail(resp) -> None:
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail")
        except ValueError:
            detail = resp.text[:200]
        raise RuntimeError(f"HTTP {resp.status_code}: {detail}")


class _AnyEnv(dict):
    """Environment where every name resolves (placeholder for unset ones)."""

    def __contains__(self, key: object) -> bool:
        return True

    def __missing__(self, key: str) -> str:
        return f"<unset:{key}>"


def read_config(config_dir: Path) -> dict[str, str]:
    texts = {}
    for resource in RESOURCES:
        path = config_dir / f"{resource}.yaml"
        texts[resource] = path.read_text(encoding="utf-8") if path.exists() else ""
    return texts


def api_password(env: Mapping[str, str]) -> str:
    if env.get("AIRFLOW_API_PASSWORD"):
        return env["AIRFLOW_API_PASSWORD"]
    vault, name = env.get("AIRFLOW_API_PASSWORD_VAULT"), env.get("AIRFLOW_API_PASSWORD_SECRET")
    if not (vault and name):
        raise SystemExit(
            "set AIRFLOW_API_PASSWORD or AIRFLOW_API_PASSWORD_VAULT + AIRFLOW_API_PASSWORD_SECRET"
        )
    from enterprise_utils.azure.keyvault import get_secret

    vault_url = vault if vault.startswith("https://") else f"https://{vault}.vault.azure.net/"
    password = get_secret(vault_url, name)
    if not password:
        raise SystemExit(f"secret {name!r} not found in {vault_url}")
    return password


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--tenant", required=True, help="e.g. lion_dev")
    parser.add_argument(
        "--config", required=True, type=Path, help="directory with variables/connections/pools.yaml"
    )
    parser.add_argument("--dry-run", action="store_true", help="validate only; no API calls")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")

    texts = read_config(args.config)
    if args.dry_run:
        # MR pipelines usually cannot see protected CI variables: check shape, not secrets.
        _, report = build(args.tenant, texts, _AnyEnv(os.environ))
    else:
        team = tenancy.parse_tenant(args.tenant).team
        api = RestApi(
            os.environ["AIRFLOW_API_URL"],
            os.environ.get("AIRFLOW_API_USER", f"{team}_api"),
            api_password(os.environ),
        )
        report = apply_tenant(args.tenant, texts, os.environ, api)

    log.info(
        "tenant %s: applied=%d pruned=%d errors=%d%s",
        report.tenant,
        len(report.applied),
        len(report.pruned),
        len(report.errors),
        " (dry run)" if args.dry_run else "",
    )
    for err in report.errors:
        log.error("tenant %s: %s", report.tenant, err)
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())
