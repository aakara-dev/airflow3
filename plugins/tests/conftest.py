"""Test environment: a real Airflow 3.4 install in multi-team mode with two tenants.

Environment must be set before anything imports airflow, so it lives at module
import time. The plugins directory is on sys.path so airflow_local_settings.py
is picked up exactly as in the image.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

PLUGINS_DIR = Path(__file__).resolve().parents[1]
DATA = Path(__file__).parent / "data"
_HOME = Path(tempfile.mkdtemp(prefix="bedrock3-airflow-home-"))
BUNDLE_ROOT = _HOME / "bundles"
TENANTS = ("lion_dev", "mvis_dev")

for t in TENANTS:
    (BUNDLE_ROOT / t).mkdir(parents=True, exist_ok=True)

ENV = {
    "AIRFLOW_HOME": str(_HOME),
    "AIRFLOW__CORE__MULTI_TEAM": "True",
    "AIRFLOW__CORE__LOAD_EXAMPLES": "False",
    "AIRFLOW__CORE__UNIT_TEST_MODE": "False",
    "AIRFLOW__CORE__AUTH_MANAGER": "enterprise_utils.auth_manager.BedrockFabAuthManager",
    "AIRFLOW__CORE__FERNET_KEY": "UZn4IMgbDZ3M7kXq3Q5rS6P-YPyQZlGyuWB5PeDZsq8=",
    "AIRFLOW__DATABASE__SQL_ALCHEMY_CONN": f"sqlite:///{_HOME}/airflow.db",
    "AIRFLOW__CORE__EXECUTOR": "LocalExecutor;" + ";".join(f"{t}=LocalExecutor" for t in TENANTS),
    "AIRFLOW__DAG_PROCESSOR__DAG_BUNDLE_CONFIG_LIST": json.dumps(
        [
            {
                "name": t,
                "classpath": "airflow.dag_processing.bundles.local.LocalDagBundle",
                "kwargs": {"path": str(BUNDLE_ROOT / t)},
                "team_name": t,
            }
            for t in TENANTS
        ]
    ),
    "BEDROCK3_TENANTS_FILE": str(DATA / "tenants.json"),
    "BEDROCK3_NODEPOOLS_FILE": str(DATA / "nodepools.json"),
}
os.environ.update(ENV)
sys.path.insert(0, str(PLUGINS_DIR))


@pytest.fixture(scope="session")
def airflow_db():
    """Migrated SQLite metadata DB with the two teams synced from the bundle config."""
    airflow = str(Path(sys.executable).with_name("airflow"))
    env = {**os.environ, "PYTHONPATH": str(PLUGINS_DIR)}
    for cmd in (["db", "migrate"], ["fab-db", "migrate"], ["teams", "sync"]):
        subprocess.run([airflow, *cmd], check=True, env=env, capture_output=True)
    return ENV["AIRFLOW__DATABASE__SQL_ALCHEMY_CONN"]


@pytest.fixture
def parse(tmp_path):
    """Parse DAG source as if it was uploaded to a tenant bundle; return the DagBag."""
    from airflow.dag_processing.dagbag import DagBag

    def _parse(tenant: str, source: str, filename: str = "dag1.py") -> DagBag:
        bundle = tmp_path / tenant
        bundle.mkdir(exist_ok=True)
        (bundle / filename).write_text(source)
        return DagBag(dag_folder=bundle, bundle_path=bundle, bundle_name=tenant)

    return _parse
