"""Declarative team config -> Airflow REST bulk calls, team-scoped and prefix-checked."""

from __future__ import annotations

import json

import pytest

from enterprise_utils import config_apply

VARS = """
lion_dev_threshold: "10"
lion_dev_cfg:
  value: {"a": 1}
  description: thresholds
lion_dev_token: ${API_TOKEN}
"""

CONNS = """
lion_dev_oracle:
  conn_type: oracle
  host: ora.internal
  port: 1521
  login: etl
  password: ${ORACLE_PASSWORD}
  extra: {"service_name": "ORCL"}
"""

POOLS = """
lion_dev_heavy:
  slots: 4
  description: big jobs
"""

ENV = {"API_TOKEN": "s3cr3t", "ORACLE_PASSWORD": "pw"}


class FakeApi:
    def __init__(self, existing=None):
        self.existing = existing or {"variables": [], "connections": [], "pools": []}
        self.calls: list[tuple[str, list]] = []

    def list(self, resource):
        return self.existing[resource]

    def bulk(self, resource, actions):
        self.calls.append((resource, actions))
        return {a["action"]: {"success": [], "errors": []} for a in actions}

    def create(self, resource, entity):
        self.calls.append((resource, [{"action": "create", "entities": [entity]}]))

    def update(self, resource, key, entity):
        self.calls.append((resource, [{"action": "update", "entities": [entity]}]))


def _entities(api, resource, action):
    return [
        e
        for r, acts in api.calls
        if r == resource
        for a in acts
        if a["action"] == action
        for e in a["entities"]
    ]


def test_entities_are_team_scoped_marked_and_secrets_substituted():
    api = FakeApi()
    report = config_apply.apply_tenant(
        "lion_dev", {"variables": VARS, "connections": CONNS, "pools": POOLS}, ENV, api
    )
    assert report.errors == []

    variables = {e["key"]: e for e in _entities(api, "variables", "create")}
    assert variables["lion_dev_threshold"]["value"] == "10"
    assert variables["lion_dev_cfg"]["value"] == '{"a": 1}'
    assert variables["lion_dev_token"]["value"] == "s3cr3t"
    assert all(
        e["team_name"] == "lion_dev" and e["description"].endswith(config_apply.MARKER)
        for e in variables.values()
    )

    (conn,) = _entities(api, "connections", "create")
    assert (conn["connection_id"], conn["password"], json.loads(conn["extra"]), conn["team_name"]) == (
        "lion_dev_oracle",
        "pw",
        {"service_name": "ORCL"},
        "lion_dev",
    )
    (pool,) = _entities(api, "pools", "create")
    assert (pool["name"], pool["slots"], pool["team_name"]) == ("lion_dev_heavy", 4, "lion_dev")


def test_payloads_match_airflow_bulk_models():
    """The bodies we send validate against Airflow 3.4's own request models."""
    from airflow.api_fastapi.core_api.datamodels.common import BulkBody
    from airflow.api_fastapi.core_api.datamodels.connections import ConnectionBody
    from airflow.api_fastapi.core_api.datamodels.pools import PoolBody
    from airflow.api_fastapi.core_api.datamodels.variables import VariableBody

    api = FakeApi(
        {
            "variables": [
                {"key": "lion_dev_old", "team_name": "lion_dev", "description": config_apply.MARKER}
            ],
            "connections": [],
            "pools": [],
        }
    )
    config_apply.apply_tenant("lion_dev", {"variables": VARS, "connections": CONNS, "pools": POOLS}, ENV, api)
    models = {"variables": VariableBody, "connections": ConnectionBody, "pools": PoolBody}
    for resource, actions in api.calls:
        if resource == "variables" and actions[0]["action"] != "delete":
            for entity in actions[0]["entities"]:  # single-item POST / PATCH body
                assert VariableBody.model_validate(entity).team_name == "lion_dev"
        else:
            BulkBody[models[resource]].model_validate({"actions": actions})


def test_unprefixed_or_foreign_keys_abort_without_any_write():
    api = FakeApi()
    report = config_apply.apply_tenant(
        "lion_dev", {"variables": "shared: x\nmvis_dev_y: z\nlion_dev_ok: 1\n"}, {}, api
    )
    assert len(report.errors) == 2
    assert api.calls == []


def test_missing_ci_variable_is_an_error_not_an_empty_secret():
    api = FakeApi()
    report = config_apply.apply_tenant("lion_dev", {"connections": CONNS}, {}, api)
    assert any("ORACLE_PASSWORD" in e for e in report.errors)
    assert api.calls == []


def test_removed_managed_entries_are_pruned_but_manual_and_foreign_ones_kept():
    api = FakeApi(
        {
            "variables": [
                {"key": "lion_dev_a", "team_name": "lion_dev", "description": config_apply.MARKER},
                {"key": "lion_dev_b", "team_name": "lion_dev", "description": f"x {config_apply.MARKER}"},
                {"key": "lion_dev_manual", "team_name": "lion_dev", "description": "by hand"},
                {"key": "mvis_dev_b", "team_name": "mvis_dev", "description": config_apply.MARKER},
            ],
            "connections": [],
            "pools": [],
        }
    )
    report = config_apply.apply_tenant("lion_dev", {"variables": "lion_dev_a: 1\n"}, {}, api)
    assert _entities(api, "variables", "delete") == ["lion_dev_b"]
    assert report.pruned == ["variable:lion_dev_b"]


def test_variables_use_post_for_new_and_patch_for_existing_keys():
    api = FakeApi(
        {
            "variables": [
                {"key": "lion_dev_threshold", "team_name": "lion_dev", "description": config_apply.MARKER}
            ],
            "connections": [],
            "pools": [],
        }
    )
    config_apply.apply_tenant(
        "lion_dev", {"variables": 'lion_dev_threshold: "1"\nlion_dev_new: "2"\n'}, {}, api
    )
    actions = {
        e["key"]: a["action"]
        for r, acts in api.calls
        if r == "variables"
        for a in acts
        for e in a["entities"]
    }
    assert actions == {"lion_dev_threshold": "update", "lion_dev_new": "create"}


def test_api_errors_are_reported():
    class FailingApi(FakeApi):
        def bulk(self, resource, actions):
            super().bulk(resource, actions)
            return {"create": {"success": [], "errors": [{"error": "forbidden", "status_code": 403}]}}

    report = config_apply.apply_tenant("lion_dev", {"pools": POOLS}, {}, FailingApi())
    assert report.errors and "forbidden" in report.errors[0] and report.applied == []


def test_dry_run_validates_without_secrets_or_network(tmp_path, monkeypatch):
    (tmp_path / "connections.yaml").write_text(CONNS)
    (tmp_path / "variables.yaml").write_text("bad_key: 1\n")
    monkeypatch.delenv("ORACLE_PASSWORD", raising=False)
    assert config_apply.main(["--tenant", "lion_dev", "--config", str(tmp_path), "--dry-run"]) == 1
    (tmp_path / "variables.yaml").write_text("lion_dev_ok: 1\n")
    assert config_apply.main(["--tenant", "lion_dev", "--config", str(tmp_path), "--dry-run"]) == 0


@pytest.mark.parametrize("spec", ["slots: x", "{}", "{slots: 1, extra_field: 2}"])
def test_bad_pool_specs_are_rejected(spec):
    _, report = config_apply.build("lion_dev", {"pools": f"lion_dev_p: {spec}\n"}, {})
    assert report.errors


def test_api_password_from_env_or_key_vault(monkeypatch):
    from enterprise_utils.azure import keyvault

    assert config_apply.api_password({"AIRFLOW_API_PASSWORD": "direct"}) == "direct"
    calls = []
    monkeypatch.setattr(keyvault, "get_secret", lambda url, name: calls.append((url, name)) or "from-kv")
    env = {
        "AIRFLOW_API_PASSWORD_VAULT": "kv-platform",
        "AIRFLOW_API_PASSWORD_SECRET": "airflow-nonprod-lion-api-password",
    }
    assert config_apply.api_password(env) == "from-kv"
    assert calls == [("https://kv-platform.vault.azure.net/", "airflow-nonprod-lion-api-password")]
    with pytest.raises(SystemExit):
        config_apply.api_password({})
