#!/usr/bin/env python3
"""Parse the team's DAGs exactly as the platform will: real DagBag, the
platform's cluster policies, tenant bundle name, multi-team mode.

Run inside the platform image (same Airflow, providers and policies as prod):
  python scripts/import_check.py --tenant lion_dev --dags dags
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tenant", required=True)
    ap.add_argument("--dags", type=Path, default=Path("dags"))
    args = ap.parse_args(argv)
    dags = args.dags.resolve()

    # Must be set before airflow is imported.
    home = tempfile.mkdtemp(prefix="airflow-ci-")
    os.environ.update(
        {
            "AIRFLOW_HOME": home,
            "AIRFLOW__CORE__MULTI_TEAM": "True",
            "AIRFLOW__CORE__LOAD_EXAMPLES": "False",
            "AIRFLOW__DATABASE__SQL_ALCHEMY_CONN": f"sqlite:///{home}/ci.db",
            # Same executors the platform gives every tenant, so a task's executor= is checked.
            "AIRFLOW__CORE__EXECUTOR": f"KubernetesExecutor;{args.tenant}=KubernetesExecutor,CeleryExecutor",
            "AIRFLOW__DAG_PROCESSOR__DAG_BUNDLE_CONFIG_LIST": json.dumps(
                [
                    {
                        "name": args.tenant,
                        "classpath": "airflow.dag_processing.bundles.local.LocalDagBundle",
                        "kwargs": {"path": str(dags)},
                        "team_name": args.tenant,
                    }
                ]
            ),
            "BEDROCK3_TENANT": args.tenant,
        }
    )
    # The image ships an empty airflow.cfg under /opt/airflow; point Airflow at a writable one.
    Path(home, "airflow.cfg").touch()
    os.environ["AIRFLOW_CONFIG"] = str(Path(home, "airflow.cfg"))

    # Airflow loads airflow_local_settings from $AIRFLOW_HOME/config, and we moved
    # AIRFLOW_HOME; keep the image's policy directory importable.
    sys.path.insert(0, os.environ.get("BEDROCK3_POLICY_DIR", "/opt/airflow/config"))

    from airflow.dag_processing.dagbag import DagBag

    if "airflow_local_settings" not in sys.modules:
        print("ERROR platform cluster policies are not loaded; run this inside the platform image")
        return 2

    bag = DagBag(dag_folder=dags, bundle_path=dags, bundle_name=args.tenant)
    for dag_id in sorted(bag.dags):
        print(f"OK    {dag_id}")
    unprefixed = [d for d in bag.dags if not d.startswith(f"{args.tenant}_")]
    if unprefixed:
        print(f"ERROR policies did not prefix: {unprefixed}")
        return 2
    for path, err in sorted(bag.import_errors.items()):
        print(f"ERROR {path}\n{err}")
    print(f"{len(bag.dags)} DAG(s) parsed, {len(bag.import_errors)} import error(s)")
    return 1 if bag.import_errors or not bag.dags else 0


if __name__ == "__main__":
    sys.exit(main())
