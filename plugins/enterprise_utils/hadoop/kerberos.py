"""Short-lived Kerberos tickets from keytabs stored in a tenant connection (base64 password)."""

from __future__ import annotations

import base64
import contextlib
import os
import subprocess
import tempfile
from collections.abc import Iterator

from enterprise_utils import tenancy
from enterprise_utils.secrets import get_conn_secret


@contextlib.contextmanager
def kerberos_ticket(principal: str, keytab_conn_id: str, tenant: str | None = None) -> Iterator[str]:
    """kinit as ``principal`` for the duration of the block; yields the KRB5CCNAME value.

    The keytab is written 0600 into a private temp dir and removed (with the
    ticket cache) on exit, so nothing outlives the task.
    """
    tenant = tenant or tenancy.current_tenant().name
    tenancy.require_owned(keytab_conn_id, tenant, "conn_id")
    encoded = get_conn_secret(keytab_conn_id)
    if not encoded:
        raise LookupError(f"keytab connection {keytab_conn_id!r} not found or has no password")

    previous = os.environ.get("KRB5CCNAME")
    with tempfile.TemporaryDirectory(prefix="krb-") as workdir:
        keytab = os.path.join(workdir, "client.keytab")
        fd = os.open(keytab, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(base64.b64decode(encoded))
        ccache = f"FILE:{os.path.join(workdir, 'ccache')}"
        env = {**os.environ, "KRB5CCNAME": ccache}
        # Fixed argv (no shell); kinit/kdestroy come from krb5-user in the image.
        subprocess.run(  # noqa: S603
            ["kinit", "-kt", keytab, principal],  # noqa: S607
            env=env,
            check=True,
            capture_output=True,
            timeout=60,
        )
        os.environ["KRB5CCNAME"] = ccache
        try:
            yield ccache
        finally:
            subprocess.run(["kdestroy"], env=env, check=False, capture_output=True, timeout=30)  # noqa: S603,S607
            if previous is None:
                os.environ.pop("KRB5CCNAME", None)
            else:
                os.environ["KRB5CCNAME"] = previous
