"""Static prefix checks a team pipeline runs before anything is uploaded."""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import validate_prefixes as vp  # noqa: E402


def check_src(tmp_path, src, tenant="lion_dev"):
    f = tmp_path / "d.py"
    f.write_text(textwrap.dedent(src))
    return vp.check_python(f, tenant)


def test_clean_dag_passes(tmp_path):
    assert (
        check_src(
            tmp_path,
            """
        from airflow.sdk import DAG, Variable
        with DAG("daily"):
            SQLExecuteQueryOperator(task_id="q", conn_id="lion_dev_oracle", pool="lion_dev_db")
        Variable.get("lion_dev_threshold")
    """,
        )
        == []
    )


def test_dag_id_claiming_other_tenant_fails(tmp_path):
    errs = check_src(tmp_path, 'from airflow.sdk import DAG\nwith DAG("mvis_dev_x"): pass\n')
    assert len(errs) == 1 and "mvis_dev" in errs[0]


def test_dag_decorator_dag_id_is_checked(tmp_path):
    errs = check_src(tmp_path, '@dag(dag_id="mvis_uat_y")\ndef f(): ...\n')
    assert len(errs) == 1


@pytest.mark.parametrize(
    "call",
    [
        'Op(task_id="t", conn_id="shared")',
        'Op(task_id="t", ssh_conn_id="mvis_dev_edge")',
        'Op(task_id="t", pool="shared")',
        'Variable.get("shared")',
        'Variable.get(key="mvis_dev_x")',
        'Connection.get("shared")',
        'BaseHook.get_connection("shared")',
        'Op(task_id="t", bash_command="{{ var.value.shared }}")',
        'Op(task_id="t", bash_command="{{ conn.mvis_dev_pg.host }}")',
    ],
)
def test_unprefixed_or_foreign_resources_fail(tmp_path, call):
    errs = check_src(tmp_path, call + "\n")
    assert len(errs) == 1, errs


def test_team_default_pool_is_allowed(tmp_path):
    assert check_src(tmp_path, 'Op(task_id="t", pool="default_pool_lion_dev")\n') == []


def test_line_numbers_are_reported(tmp_path):
    errs = check_src(tmp_path, '\n\nOp(task_id="t", conn_id="shared")\n')
    assert ":3:" in errs[0]


def test_config_keys_must_be_prefixed(tmp_path):
    f = tmp_path / "variables.yaml"
    f.write_text("lion_dev_ok: 1\nshared: 2\nmvis_dev_x: 3\n")
    errs = vp.check_config(f, "lion_dev")
    assert len(errs) == 2


def test_config_must_not_contain_inline_passwords(tmp_path):
    f = tmp_path / "connections.yaml"
    f.write_text("lion_dev_pg:\n  conn_type: postgres\n  password: hunter2\n")
    errs = vp.check_config(f, "lion_dev")
    assert len(errs) == 1 and "placeholder" in errs[0]


def test_config_password_placeholder_is_allowed(tmp_path):
    f = tmp_path / "connections.yaml"
    f.write_text("lion_dev_pg:\n  conn_type: postgres\n  password: ${PG_PASSWORD}\n")
    assert vp.check_config(f, "lion_dev") == []


def test_pool_keys_must_be_prefixed(tmp_path):
    f = tmp_path / "pools.yaml"
    f.write_text("lion_dev_heavy:\n  slots: 2\nshared:\n  slots: 1\n")
    assert len(vp.check_config(f, "lion_dev")) == 1


def test_main_exit_code(tmp_path, capsys):
    (tmp_path / "dags").mkdir()
    (tmp_path / "dags" / "a.py").write_text('Op(conn_id="shared")\n')
    assert vp.main(["--tenant", "lion_dev", "--dags", str(tmp_path / "dags")]) == 1
    assert "shared" in capsys.readouterr().out
