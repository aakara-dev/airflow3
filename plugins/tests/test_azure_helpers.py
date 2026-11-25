"""Azure helpers: tenant scoping and request shapes, with SDK clients faked at the boundary."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from enterprise_utils import tenancy

# --- scratch storage ---------------------------------------------------------------


def test_scratch_blob_name_is_confined_to_tenant_prefix(monkeypatch):
    from enterprise_utils.azure import storage

    monkeypatch.setenv("BEDROCK3_TENANT", "lion_dev")
    assert storage.scratch_blob_name("run1/out.parquet") == "lion_dev/run1/out.parquet"


@pytest.mark.parametrize("bad", ["../mvis_dev/x", "/abs/x", "a/../../x", ""])
def test_scratch_blob_name_rejects_escapes(monkeypatch, bad):
    from enterprise_utils.azure import storage

    monkeypatch.setenv("BEDROCK3_TENANT", "lion_dev")
    with pytest.raises(tenancy.TenancyViolation):
        storage.scratch_blob_name(bad)


def test_upload_scratch_writes_under_tenant_prefix(monkeypatch):
    from enterprise_utils.azure import storage

    monkeypatch.setenv("BEDROCK3_TENANT", "lion_dev")
    uploads = []
    fake = SimpleNamespace(upload_blob=lambda name, data, overwrite: uploads.append((name, data, overwrite)))
    monkeypatch.setattr(storage, "_scratch_container", lambda: fake)
    assert storage.upload_scratch("tmp/a.csv", b"x") == "lion_dev/tmp/a.csv"
    assert uploads == [("lion_dev/tmp/a.csv", b"x", True)]


# --- App Configuration ---------------------------------------------------------------


def test_appconfig_reads_with_tenant_label(monkeypatch):
    from enterprise_utils.azure import appconfig

    monkeypatch.setenv("BEDROCK3_TENANT", "mvis_uat")
    seen = {}

    class FakeClient:
        def get_configuration_setting(self, key, label):
            seen.update(key=key, label=label)
            return SimpleNamespace(value="42")

    monkeypatch.setattr(appconfig, "_client", lambda endpoint: FakeClient())
    assert appconfig.get_setting("https://cfg.azconfig.io", "batch:size") == "42"
    assert seen == {"key": "batch:size", "label": "mvis_uat"}


# --- VM power operations ----------------------------------------------------------------


def test_vm_power_dispatches_to_compute_client(monkeypatch):
    from enterprise_utils.azure import vm

    calls = []

    class Poller:
        def result(self):
            calls.append("waited")

    class FakeVMs:
        def begin_deallocate(self, rg, name):
            calls.append(("deallocate", rg, name))
            return Poller()

    monkeypatch.setattr(vm, "_compute", lambda sub: SimpleNamespace(virtual_machines=FakeVMs()))
    vm.set_power_state("sub-1", "rg-x", "vm-edge01", "deallocate")
    assert calls == [("deallocate", "rg-x", "vm-edge01"), "waited"]


def test_vm_power_rejects_unknown_action():
    from enterprise_utils.azure import vm

    with pytest.raises(ValueError, match="action"):
        vm.set_power_state("s", "rg", "vm", "delete")


# --- Databricks ------------------------------------------------------------------------


class FakeHttp:
    def __init__(self, states):
        self.states = list(states)
        self.requests = []

    def post(self, url, json, headers, timeout):
        self.requests.append(("POST", url, json, headers))
        return SimpleNamespace(json=lambda: {"run_id": 77}, raise_for_status=lambda: None)

    def get(self, url, params, headers, timeout):
        self.requests.append(("GET", url, params, headers))
        life, result = self.states.pop(0)
        return SimpleNamespace(
            json=lambda: {
                "state": {"life_cycle_state": life, "result_state": result},
                "run_page_url": "https://dbx/run/77",
            },
            raise_for_status=lambda: None,
        )


def test_databricks_run_now_uses_entra_token(monkeypatch):
    from enterprise_utils.azure import databricks

    scopes = []
    monkeypatch.setattr(databricks, "get_token", lambda scope: scopes.append(scope) or "tok")
    http = FakeHttp([])
    run_id = databricks.run_job("https://adb-1.azuredatabricks.net", 123, {"date": "2026-11-25"}, http=http)
    assert run_id == 77
    method, url, body, headers = http.requests[0]
    assert url == "https://adb-1.azuredatabricks.net/api/2.1/jobs/run-now"
    assert body == {"job_id": 123, "job_parameters": {"date": "2026-11-25"}}
    assert headers["Authorization"] == "Bearer tok"
    assert scopes == [f"{databricks.AZURE_DATABRICKS_APP_ID}/.default"]


def test_databricks_wait_raises_on_failed_run(monkeypatch):
    from enterprise_utils.azure import databricks

    monkeypatch.setattr(databricks, "get_token", lambda scope: "tok")
    http = FakeHttp([("RUNNING", None), ("TERMINATED", "FAILED")])
    with pytest.raises(RuntimeError, match="FAILED"):
        databricks.wait_for_run("https://adb-1.azuredatabricks.net", 77, poll_seconds=0, http=http)


def test_databricks_wait_returns_on_success(monkeypatch):
    from enterprise_utils.azure import databricks

    monkeypatch.setattr(databricks, "get_token", lambda scope: "tok")
    http = FakeHttp([("PENDING", None), ("TERMINATED", "SUCCESS")])
    assert (
        databricks.wait_for_run("https://adb-1.azuredatabricks.net", 77, poll_seconds=0, http=http)
        == "SUCCESS"
    )
