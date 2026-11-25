"""Kerberos-secured Hadoop edge-node connectivity (JDBC Hive/Impala/Spark, SSH).

Keytabs and keys live in the team Key Vault (base64 for keytabs) and are read
with the tenant identity only for the duration of a ``kerberos_ticket`` block.
krb5.conf is mounted by the platform at $KRB5_CONFIG.
"""
