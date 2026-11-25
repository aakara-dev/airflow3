"""SSH to Kerberos-secured Hadoop edge nodes.

Two modes:
  * GSSAPI (default): run inside ``kerberos_ticket(...)``; no key material.
  * private key: key text in the password of a tenant connection, never on disk.

Host keys are checked against the system known_hosts; unknown hosts are rejected.
"""

from __future__ import annotations

import io

import paramiko

from enterprise_utils import tenancy
from enterprise_utils.secrets import get_conn_secret


def _load_private_key(text: str):
    for cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            return cls.from_private_key(io.StringIO(text))
        except paramiko.SSHException:
            continue
    raise paramiko.SSHException("unsupported private key format")


def edge_node_client(
    host: str,
    username: str,
    tenant: str | None = None,
    port: int = 22,
    private_key_conn_id: str | None = None,
    timeout: float = 30,
):
    client = paramiko.SSHClient()
    client.load_system_host_keys()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    kwargs = {
        "hostname": host,
        "port": port,
        "username": username,
        "timeout": timeout,
        "allow_agent": False,
        "look_for_keys": False,
    }
    if private_key_conn_id:
        tenant = tenant or tenancy.current_tenant().name
        tenancy.require_owned(private_key_conn_id, tenant, "conn_id")
        key_text = get_conn_secret(private_key_conn_id)
        if not key_text:
            raise LookupError(f"SSH key connection {private_key_conn_id!r} not found or has no password")
        client.connect(pkey=_load_private_key(key_text), gss_auth=False, **kwargs)
    else:
        client.connect(gss_auth=True, gss_kex=True, gss_deleg_creds=False, **kwargs)
    return client
