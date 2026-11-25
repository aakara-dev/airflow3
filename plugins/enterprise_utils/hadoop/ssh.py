"""SSH to Kerberos-secured Hadoop edge nodes.

Two modes:
  * GSSAPI (default): run inside ``kerberos_ticket(...)``; no key material.
  * private key: key text stored in the team Key Vault, never on disk.

Host keys are checked against the system known_hosts; unknown hosts are rejected.
"""

from __future__ import annotations

import io

import paramiko

from enterprise_utils import tenancy
from enterprise_utils.azure.keyvault import get_team_secret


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
    private_key_kv_secret: str | None = None,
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
    if private_key_kv_secret:
        tenant = tenant or tenancy.current_tenant().name
        key_text = get_team_secret(tenant, private_key_kv_secret)
        if not key_text:
            raise LookupError(f"SSH key secret {private_key_kv_secret!r} not found for {tenant!r}")
        client.connect(pkey=_load_private_key(key_text), gss_auth=False, **kwargs)
    else:
        client.connect(gss_auth=True, gss_kex=True, gss_deleg_creds=False, **kwargs)
    return client
