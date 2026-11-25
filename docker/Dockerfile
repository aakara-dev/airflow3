# syntax=docker/dockerfile:1.7
# Bedrock3 Airflow image: Apache Airflow 3.4.0 + Azure/Kerberos tooling +
# enterprise_utils + cluster policies. Build from the repository root:
#   docker build -f docker/Dockerfile -t bedrock3-airflow:3.4.0-<rev> .
#   docker build -f docker/Dockerfile --target test .     # runs the plugin test suite

ARG BASE_IMAGE=apache/airflow:3.4.0-python3.12@sha256:818f94affc5bd7ce0be0cc04f2ace09aa8382e65190a73a08881229ff32700cb

# The base ships libsasl2 "2.1.28+dfsg1-9+dhi1", no longer in any repo; the
# hardened repo now has "...-9+deb13u0+dhi2", which dpkg orders *below* dhi1, so
# -dev/-gssapi cannot be installed without moving the whole SASL family to it.
# Bump together with BASE_IMAGE (check: apt-cache madison libsasl2-2).
ARG SASL_VERSION=2.1.28+dfsg1-9+deb13u0+dhi2

# --- system packages shared by builder and runtime ----------------------------------
FROM ${BASE_IMAGE} AS os
ARG SASL_VERSION
USER root
# krb5-user: kinit/kdestroy for keytab auth; libsasl2-*: SASL/GSSAPI for Hive/Impala
# Thrift; default-jre-headless: JVM for JDBC drivers; openssh-client for edge nodes.
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --allow-downgrades \
      "libsasl2-2=${SASL_VERSION}" \
      "libsasl2-modules=${SASL_VERSION}" \
      "libsasl2-dev=${SASL_VERSION}" \
      "libsasl2-modules-gssapi-mit=${SASL_VERSION}" \
      krb5-user \
      default-jre-headless \
      openssh-client \
 && apt-get clean \
 && rm -rf /var/lib/apt/lists/* /etc/krb5.conf
USER airflow

# --- builder: compilers + Kerberos headers for sdists without wheels (gssapi) --------
FROM os AS builder
ARG AIRFLOW_VERSION=3.4.0
USER root
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends build-essential libkrb5-dev \
 && rm -rf /var/lib/apt/lists/*
USER airflow
COPY --chown=airflow:0 docker/requirements.txt docker/constraints-3.4.0-python3.12.txt /tmp/build/
RUN pip install --no-cache-dir \
      "apache-airflow==${AIRFLOW_VERSION}" \
      -r /tmp/build/requirements.txt \
      --constraint /tmp/build/constraints-3.4.0-python3.12.txt
# enterprise_utils as an installed package (importable by DAGs, CLI and jobs).
COPY --chown=airflow:0 plugins/pyproject.toml /tmp/build/plugins/pyproject.toml
COPY --chown=airflow:0 plugins/enterprise_utils /tmp/build/plugins/enterprise_utils
RUN pip install --no-cache-dir --no-deps /tmp/build/plugins

# --- runtime: no compilers; the official image keeps Python packages in ~/.local ----
FROM os AS runtime
COPY --from=builder --chown=airflow:0 /home/airflow/.local /home/airflow/.local
# Cluster policies: Airflow imports airflow_local_settings from $AIRFLOW_HOME/config.
COPY --chown=airflow:0 plugins/airflow_local_settings.py /opt/airflow/config/airflow_local_settings.py
# All configuration comes from env vars. Without an airflow.cfg, Airflow would try
# to generate one at startup: that fails on the read-only root filesystem and would
# write env-supplied values (incl. secrets) to disk.
RUN install -m 0440 /dev/null /opt/airflow/airflow.cfg
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    JAVA_HOME=/usr/lib/jvm/default-java \
    AIRFLOW__CORE__LOAD_EXAMPLES=False \
    BEDROCK3_TENANTS_FILE=/opt/airflow/platform/tenants.json

# --- test: runtime + pytest, runs the policy/library suite against this exact image ---
FROM runtime AS test
RUN pip install --no-cache-dir pytest==8.4.2
COPY --chown=airflow:0 plugins /opt/airflow/bedrock3-tests
WORKDIR /opt/airflow/bedrock3-tests
RUN python -m pytest -q -p no:cacheprovider tests

FROM runtime
