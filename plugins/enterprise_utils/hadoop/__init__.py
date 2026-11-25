"""Kerberos-secured Hadoop edge-node connectivity (JDBC Hive/Impala/Spark, SSH).

Keytabs (base64) and private keys live in the password of a tenant-prefixed
Airflow connection and are read through the team-scoped Execution API only for
the duration of a ``kerberos_ticket`` block or SSH connect.
krb5.conf is mounted by the platform at $KRB5_CONFIG.
"""
