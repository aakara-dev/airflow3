"""Kerberized JDBC to Hive / Impala / Spark Thrift Server via JayDeBeApi.

    with kerberos_ticket("etl@CORP.EXAMPLE", "etl-keytab"):
        url = hive_jdbc_url("hs2.corp", 10000, "sales", "hive/_HOST@CORP.EXAMPLE")
        jars = ["/opt/jdbc/hive-jdbc-standalone.jar"]
        with jdbc_connection(url, "org.apache.hive.jdbc.HiveDriver", jars) as conn:
            ...

Driver jars are not bundled (licensing); mount or bake them under /opt/jdbc.
Spark Thrift Server speaks the HiveServer2 protocol, so use hive_jdbc_url.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator


def hive_jdbc_url(host: str, port: int, database: str, service_principal: str, ssl: bool = True) -> str:
    url = f"jdbc:hive2://{host}:{port}/{database};principal={service_principal}"
    return url + (";ssl=true" if ssl else "")


def impala_jdbc_url(
    host: str, port: int, database: str, service_name: str, host_fqdn: str, realm: str
) -> str:
    # Cloudera Impala JDBC driver: AuthMech=1 is Kerberos.
    return (
        f"jdbc:impala://{host}:{port}/{database};AuthMech=1;KrbRealm={realm};"
        f"KrbHostFQDN={host_fqdn};KrbServiceName={service_name}"
    )


def kerberos_jvm_options() -> list[str]:
    opts = ["-Djavax.security.auth.useSubjectCredsOnly=false"]
    if os.environ.get("KRB5_CONFIG"):
        opts.append(f"-Djava.security.krb5.conf={os.environ['KRB5_CONFIG']}")
    return opts


@contextlib.contextmanager
def jdbc_connection(url: str, driver_class: str, jars: list[str]) -> Iterator[object]:
    """Open a JDBC connection using the Kerberos ticket cache of the current process."""
    import jaydebeapi
    import jpype

    if not jpype.isJVMStarted():
        jpype.startJVM(*kerberos_jvm_options(), classpath=jars)
    conn = jaydebeapi.connect(driver_class, url, jars=jars)
    try:
        yield conn
    finally:
        conn.close()


@contextlib.contextmanager
def impyla_connection(
    host: str, port: int, service_name: str = "impala", database: str = "default", use_ssl: bool = True
) -> Iterator[object]:
    """Pure-Python Impala/Hive connection with GSSAPI (no JVM)."""
    from impala.dbapi import connect

    conn = connect(
        host=host,
        port=port,
        database=database,
        auth_mechanism="GSSAPI",
        kerberos_service_name=service_name,
        use_ssl=use_ssl,
    )
    try:
        yield conn
    finally:
        conn.close()
