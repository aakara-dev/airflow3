"""Write-time guard on Variable and Connection rows, whatever the write path
(UI, REST API, CLI, config-sync). Registered from airflow_local_settings, which
every Airflow component imports.

Rules
  * team row (team_name set): key must start with "{team_name}_"
  * global row (team_name NULL): visible to every team in multi-team mode, so it
    must be explicitly named "global_*" and must not pose as a tenant.
"""

from __future__ import annotations

from sqlalchemy import event
from sqlalchemy.orm import Session

from enterprise_utils import tenancy

_GUARDED = {"variable": "key", "connection": "conn_id"}
_registered = False


def check_row(table: str, key: str, team_name: str | None) -> None:
    kind = "variable" if table == "variable" else "conn_id"
    if team_name:
        tenancy.require_owned(key, team_name, kind)
        return
    if tenancy.tenant_of(key):
        raise tenancy.TenancyViolation(
            f"global {kind} {key!r} claims tenant {tenancy.tenant_of(key)!r}; create it with team_name set"
        )
    if not key.startswith("global_"):
        raise tenancy.TenancyViolation(
            f"global {kind} {key!r} is visible to every team and must be named 'global_*'"
        )


def _before_flush(session, flush_context, instances) -> None:
    for obj in list(session.new) + list(session.dirty):
        table = getattr(obj, "__tablename__", None)
        if table in _GUARDED:
            check_row(table, getattr(obj, _GUARDED[table]), getattr(obj, "team_name", None))


def register() -> None:
    global _registered
    if not _registered:
        event.listen(Session, "before_flush", _before_flush)
        _registered = True
