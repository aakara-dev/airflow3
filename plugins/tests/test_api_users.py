"""Per-team API users end to end: rbac_sync -> /auth/token -> REST -> metadata DB.

Runs config_apply against the real Airflow 3.4 api-server app (in-process
TestClient) as "lion_api" and checks that the team's own rows land with the
right team_name while every cross-team read or write is refused.
"""

from __future__ import annotations

from urllib.parse import quote

import pytest

from enterprise_utils import config_apply


class ClientApi:
    """config_apply.Api over a FastAPI TestClient (same calls as config_apply.RestApi)."""

    def __init__(self, client, username, password):
        resp = client.post("/auth/token", json={"username": username, "password": password})
        resp.raise_for_status()
        self.client = client
        self.headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}

    def list(self, resource):
        key, _ = config_apply.RESOURCES[resource]
        resp = self.client.get(f"/api/v2/{resource}", params={"limit": 100}, headers=self.headers)
        resp.raise_for_status()
        return resp.json()[key]

    def bulk(self, resource, actions):
        resp = self.client.patch(f"/api/v2/{resource}", json={"actions": actions}, headers=self.headers)
        resp.raise_for_status()
        return resp.json()

    def create(self, resource, entity):
        config_apply._raise_with_detail(
            self.client.post(f"/api/v2/{resource}", json=entity, headers=self.headers)
        )

    def update(self, resource, key, entity):
        config_apply._raise_with_detail(
            self.client.patch(f"/api/v2/{resource}/{quote(key, safe='')}", json=entity, headers=self.headers)
        )


@pytest.fixture(scope="module")
def client(airflow_db):
    from airflow.api_fastapi.app import create_app
    from airflow.providers.fab.www.security_appless import ApplessAirflowSecurityManager
    from airflow.utils.session import create_session
    from fastapi.testclient import TestClient

    from enterprise_utils import rbac_sync

    with create_session() as s:
        sm = ApplessAirflowSecurityManager(session=s)
        rbac_sync.sync(sm, ["lion_dev", "mvis_dev"])
        rbac_sync.sync_api_users(sm, {"lion": "pw-lion", "mvis": "pw-mvis"})
    with TestClient(create_app(apps="core")) as c:
        yield c


@pytest.fixture
def lion(client):
    return ClientApi(client, "lion_api", "pw-lion")


@pytest.fixture
def mvis(client):
    return ClientApi(client, "mvis_api", "pw-mvis")


def _rows(model, prefix):
    from airflow.utils.session import create_session

    key = {"variable": "key", "connection": "conn_id", "slot_pool": "pool"}[model.__tablename__]
    with create_session() as s:
        return {getattr(r, key): r.team_name for r in s.query(model) if getattr(r, key).startswith(prefix)}


def test_wrong_password_gets_no_token(client):
    assert client.post("/auth/token", json={"username": "lion_api", "password": "nope"}).status_code == 401


def test_config_apply_writes_team_scoped_rows(lion):
    from airflow.models import Connection, Pool, Variable

    texts = {
        "variables": 'lion_dev_threshold: "10"\nlion_dev_token: ${TOKEN}\n',
        "connections": "lion_dev_pg:\n  conn_type: postgres\n  host: pg\n  password: ${PW}\n",
        "pools": "lion_dev_heavy:\n  slots: 3\n",
    }
    report = config_apply.apply_tenant("lion_dev", texts, {"TOKEN": "t", "PW": "p"}, lion)
    assert report.errors == []
    assert _rows(Variable, "lion_dev_") == {"lion_dev_threshold": "lion_dev", "lion_dev_token": "lion_dev"}
    assert _rows(Connection, "lion_dev_") == {"lion_dev_pg": "lion_dev"}
    assert _rows(Pool, "lion_dev_") == {"lion_dev_heavy": "lion_dev"}

    # second run updates in place and prunes what the file dropped
    report = config_apply.apply_tenant("lion_dev", {"variables": 'lion_dev_threshold: "11"\n'}, {}, lion)
    assert report.errors == []
    assert set(_rows(Variable, "lion_dev_")) == {"lion_dev_threshold"}
    assert _rows(Connection, "lion_dev_") == {} and _rows(Pool, "lion_dev_") == {}


def test_api_user_cannot_write_or_see_another_team(lion, mvis):
    from airflow.models import Variable

    assert config_apply.apply_tenant("mvis_dev", {"variables": "mvis_dev_secret: s\n"}, {}, mvis).errors == []

    # lion's config_apply refuses foreign keys before sending anything ...
    assert config_apply.apply_tenant("mvis_dev", {"variables": "mvis_dev_x: 1\n"}, {}, lion).errors
    # ... and the api-server refuses them even when sent directly.
    with pytest.raises(RuntimeError, match="403"):
        lion.create("variables", {"key": "mvis_dev_x", "value": "1", "team_name": "mvis_dev"})
    with pytest.raises(RuntimeError, match="403"):
        lion.update(
            "variables",
            "mvis_dev_secret",
            {"key": "mvis_dev_secret", "value": "pwn", "team_name": "mvis_dev"},
        )
    resp = lion.client.patch(
        "/api/v2/connections",
        headers=lion.headers,
        json={
            "actions": [
                {
                    "action": "create",
                    "entities": [
                        {"connection_id": "mvis_dev_c", "conn_type": "http", "team_name": "mvis_dev"}
                    ],
                }
            ]
        },
    )
    assert resp.status_code == 403

    assert all(not r["key"].startswith("mvis_dev_") for r in lion.list("variables"))
    assert lion.client.get("/api/v2/variables/mvis_dev_secret", headers=lion.headers).status_code == 403
    assert _rows(Variable, "mvis_dev_") == {"mvis_dev_secret": "mvis_dev"}


def test_api_user_cannot_create_global_rows(lion):
    with pytest.raises(RuntimeError, match="403"):
        lion.create("variables", {"key": "global_x", "value": "1"})
    with pytest.raises(RuntimeError, match="403"):
        lion.create("variables", {"key": "lion_dev_x", "value": "1"})  # no team_name -> global row


def test_api_user_has_no_dag_or_admin_access(lion):
    assert lion.client.get("/api/v2/dags", headers=lion.headers).json().get("total_entries", 0) == 0
    assert lion.client.get("/api/v2/config", headers=lion.headers).status_code == 403
