"""Example tenant DAGs: producer/consumer linked by an Asset.

The dag_ids below are unprefixed on purpose: the platform registers them as
"{team}_{env}_sales_ingest" / "..._sales_report" in whichever env they are deployed to.
Connection and variable ids are environment-specific, so they are read from the
TENANT at runtime rather than hard-coded.
"""

from __future__ import annotations

import os

import pendulum
from airflow.sdk import DAG, Asset, task
from enterprise_utils import nodepools
from enterprise_utils.azure import storage

TENANT = os.environ.get("BEDROCK3_TENANT", "lion_dev")
SALES_RAW = Asset(name=f"{TENANT}_sales_raw", uri=f"bedrock3://{TENANT}/sales/raw")

with DAG(
    "sales_ingest",
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    schedule="@daily",
    catchup=False,
    tags=["example"],
):

    # Light bookkeeping: shared Celery workers, no pod start-up cost.
    @task(executor="CeleryExecutor", queue=nodepools.celery("workernodepool1"))
    def start() -> None:
        print("starting sales ingest")

    # Data work: KubernetesExecutor (default) on the bigger node pool, team identity.
    @task(outlets=[SALES_RAW], executor_config=nodepools.k8s("workernodepool2"))
    def extract(ds: str | None = None) -> str:
        # Scratch space is confined to the team's folders by Azure ABAC; the helper builds the name.
        return storage.upload_scratch(f"sales/{ds}/raw.csv", b"id,amount\n1,10\n")

    start() >> extract()


with DAG(
    "sales_report",
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    schedule=[SALES_RAW],  # asset-driven: runs when sales_ingest updates the asset
    catchup=False,
    tags=["example"],
):

    @task
    def report() -> None:
        from airflow.sdk import Variable

        threshold = Variable.get(f"{TENANT}_alert_threshold", default="0")
        print(f"report over threshold {threshold}")

    report()
