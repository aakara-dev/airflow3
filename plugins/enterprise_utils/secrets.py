"""Team secrets stored as Airflow connections.

There are no team Key Vaults: each team manages its secrets as connections
through its own Airflow API user (``{team}_api``). In multi-team mode the
Execution API returns only connections of the task's team (plus ``global_*``),
so a lookup by conn_id cannot reach another team's secret.

Conventions (all conn ids carry the tenant prefix):
  {tenant}_ms_teams_webhook   password = Teams webhook URL
  {tenant}_smtp               login/password for the SMTP relay
  any keytab / SSH key        password = base64 keytab or private key text
"""

from __future__ import annotations


def get_connection(conn_id: str):
    """The connection, or None if it does not exist (or is not visible to this team)."""
    from airflow.sdk import Connection
    from airflow.sdk.exceptions import AirflowNotFoundException

    try:
        return Connection.get(conn_id)
    except AirflowNotFoundException:
        return None


def get_conn_secret(conn_id: str) -> str | None:
    """Password of ``conn_id``, or None when the connection or its password is missing."""
    conn = get_connection(conn_id)
    return (conn.password or None) if conn is not None else None
