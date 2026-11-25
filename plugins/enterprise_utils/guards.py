"""Write-time guard on Variable and Connection rows, whatever the write path
(UI, REST API, CLI). Registered from airflow_local_settings, which every
Airflow component imports. Two hooks: ``before_flush`` for ORM objects, and
``do_orm_execute`` for INSERT statements, because ``Variable.set`` (used by the
REST API) writes through a dialect-specific upsert that never reaches a flush.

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


def _do_orm_execute(state) -> None:
    if not state.is_insert:
        return
    table = getattr(getattr(state.statement, "table", None), "name", None)
    if table not in _GUARDED:
        return
    params = dict(state.statement.compile().params)
    rows = state.parameters if isinstance(state.parameters, list) else [state.parameters or {}]
    for row in rows:
        values = {**params, **(row or {})}
        key = values.get(_GUARDED[table])
        if key is not None:
            check_row(table, key, values.get("team_name"))


def register() -> None:
    global _registered
    if not _registered:
        event.listen(Session, "before_flush", _before_flush)
        event.listen(Session, "do_orm_execute", _do_orm_execute)
        _registered = True
