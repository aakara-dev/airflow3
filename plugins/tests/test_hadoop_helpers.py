"""Kerberos/JDBC/SSH helpers: ticket lifecycle and connection parameters."""

from __future__ import annotations

import base64
import os
import stat
from types import SimpleNamespace

import pytest

KEYTAB = b"\x05\x02fake-keytab"


@pytest.fixture
def conn_secret(monkeypatch):
    from enterprise_utils.hadoop import kerberos

    store = {"lion_dev_etl_keytab": base64.b64encode(KEYTAB).decode(), "lion_dev_edge_key": "KEY"}
    monkeypatch.setattr(kerberos, "get_conn_secret", store.get)
    return store


def test_kerberos_ticket_runs_kinit_with_private_keytab_and_cleans_up(monkeypatch, conn_secret):
    from enterprise_utils.hadoop import kerberos

    runs = []

    def fake_run(cmd, env, check, capture_output, timeout):
        keytab = cmd[2] if cmd[0] == "kinit" else None
        if keytab:
            assert open(keytab, "rb").read() == KEYTAB
            assert stat.S_IMODE(os.stat(keytab).st_mode) == 0o600
        runs.append((cmd, env["KRB5CCNAME"]))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(kerberos.subprocess, "run", fake_run)
    monkeypatch.delenv("KRB5CCNAME", raising=False)
    with kerberos.kerberos_ticket("etl@CORP.EXAMPLE", "lion_dev_etl_keytab", tenant="lion_dev") as ccache:
        assert os.environ["KRB5CCNAME"] == ccache
        keytab_path = runs[0][0][2]
        assert os.path.exists(keytab_path)
    assert runs[0][0] == ["kinit", "-kt", keytab_path, "etl@CORP.EXAMPLE"]
    assert runs[1][0][0] == "kdestroy"
    assert not os.path.exists(keytab_path)
    assert "KRB5CCNAME" not in os.environ


def test_kerberos_ticket_fails_clearly_when_keytab_missing(conn_secret):
    from enterprise_utils.hadoop import kerberos

    with (
        pytest.raises(LookupError, match="lion_dev_no_such"),
        kerberos.kerberos_ticket("p@R", "lion_dev_no_such", tenant="lion_dev"),
    ):
        pass


def test_kerberos_ticket_refuses_another_tenants_connection(conn_secret):
    from enterprise_utils import tenancy
    from enterprise_utils.hadoop import kerberos

    with (
        pytest.raises(tenancy.TenancyViolation, match="mvis_dev"),
        kerberos.kerberos_ticket("p@R", "mvis_dev_keytab", tenant="lion_dev"),
    ):
        pass


def test_hive_jdbc_url_carries_service_principal():
    from enterprise_utils.hadoop import jdbc

    assert jdbc.hive_jdbc_url("hs2.corp", 10000, "sales", "hive/_HOST@CORP.EXAMPLE", ssl=True) == (
        "jdbc:hive2://hs2.corp:10000/sales;principal=hive/_HOST@CORP.EXAMPLE;ssl=true"
    )


def test_impala_jdbc_url_uses_kerberos_auth_mech():
    from enterprise_utils.hadoop import jdbc

    url = jdbc.impala_jdbc_url("impala.corp", 21050, "default", "impala", "impala.corp", "CORP.EXAMPLE")
    assert url == (
        "jdbc:impala://impala.corp:21050/default;AuthMech=1;KrbRealm=CORP.EXAMPLE;"
        "KrbHostFQDN=impala.corp;KrbServiceName=impala"
    )


def test_jvm_options_enable_kerberos_from_ticket_cache(monkeypatch):
    from enterprise_utils.hadoop import jdbc

    monkeypatch.setenv("KRB5_CONFIG", "/opt/airflow/platform/krb5.conf")
    opts = jdbc.kerberos_jvm_options()
    assert "-Djavax.security.auth.useSubjectCredsOnly=false" in opts
    assert "-Djava.security.krb5.conf=/opt/airflow/platform/krb5.conf" in opts


def test_ssh_client_uses_gssapi_when_no_key(monkeypatch, conn_secret):
    from enterprise_utils.hadoop import ssh

    connects = []

    class FakeClient:
        def load_system_host_keys(self): ...
        def set_missing_host_key_policy(self, p):
            self.policy = p

        def connect(self, **kw):
            connects.append(kw)

    monkeypatch.setattr(ssh.paramiko, "SSHClient", FakeClient)
    ssh.edge_node_client("edge01.corp", "etl", tenant="lion_dev")
    assert connects[0]["gss_auth"] is True and connects[0]["gss_kex"] is True
    assert connects[0]["hostname"] == "edge01.corp" and connects[0]["username"] == "etl"


def test_ssh_client_loads_private_key_from_connection(monkeypatch, conn_secret):
    from enterprise_utils.hadoop import ssh

    connects = []

    class FakeClient:
        def load_system_host_keys(self): ...
        def set_missing_host_key_policy(self, p): ...
        def connect(self, **kw):
            connects.append(kw)

    monkeypatch.setattr(ssh.paramiko, "SSHClient", FakeClient)
    monkeypatch.setattr(ssh, "_load_private_key", lambda text: ("PKEY", text))
    monkeypatch.setattr(ssh, "get_conn_secret", conn_secret.get)
    ssh.edge_node_client("edge01.corp", "etl", tenant="lion_dev", private_key_conn_id="lion_dev_edge_key")
    assert connects[0]["pkey"] == ("PKEY", "KEY") and connects[0]["gss_auth"] is False
