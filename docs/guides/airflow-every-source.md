# Every source through a contract, in Airflow

If every source ingestion ends with a contract check, a bad batch stops at the door instead of reaching the
transformations, the reports and the people who read them. This guide sets that up step by step with SQL Server
and Windows authentication: one contract per source, one gate task per DAG, a safe rollout, and a DAG factory for
all sources.

## How it fits together

```mermaid
flowchart LR
  G[("Contracts in Git<br/>one ODCS file per source")] -. read on every run .-> C
  L["Load to staging<br/>SQL Server source,<br/>tagged with load_id"] --> C{{"Contract gate<br/>schema, rules,<br/>SLA, volume"}}
  C -- pass --> R["Reconcile<br/>source vs target"] --> T["Transform<br/>dbt build, then publish"]
  C -- fail --> S["Stop and alert<br/>producing team and<br/>platform team"]
  C -. logged .-> M[("odcr_meta tables<br/>every check, per batch")]
  R -. logged .-> M
  style C stroke-width:3px
  style S stroke:#d33,stroke-width:2px
```

Every DAG loads its source into staging, then the contract gate checks that batch. A pass lets reconciliation and
the transformations run; a fail stops the DAG and alerts the team that owns the source.

## Step 1: Install odcr and create the project

```bash
pip install odcr-sqlserver        # in the Airflow image or environment
odcr init odcr --adapter sqlserver
```

For SQL Server the image also needs Microsoft's ODBC Driver 18 (`msodbcsql18`). The project is a folder in your
DAGs repository, so contracts are reviewed and deployed like code:

```text
odcr/
  odcr.yaml                      connections, environments, alerts
  contracts/sales/orders.odcs.yaml
  reconciliations/orders.recon.yaml
```

## Step 2: One contract per source

Let odcr draft the contract from the table the source already loads into, then review it with the team that
produces the data: the contract is an agreement, not a profile.

```bash
odcr generate dbo.orders -C main --where "load_id = '20261201'"
```

```yaml
apiVersion: v3.2.0
kind: DataContract
id: orders
version: 1.0.0
status: draft                 # observe mode until the rollout is done
schema:
  - name: orders
    physicalName: dbo.orders
    properties:
      - name: order_id
        logicalType: integer
        required: true
        unique: true
      - name: customer_id
        logicalType: integer
        quality:
          - metric: nullValues          # the usual NULL share must not jump
            unit: percent
            arguments: {comparedTo: previousRuns}
            mustBeLessOrEqualTo: 5
            severity: warning
      - name: status
        logicalType: string
        quality:
          - metric: invalidValues
            arguments: {validValues: [NEW, PAID, SHIPPED, CANCELLED]}
    quality:
      - metric: rowCount                # catches partial and doubled loads
        arguments: {comparedTo: previousRuns}
        mustBeBetween: [50, 200]
slaDefaultElement: orders.order_date
slaProperties:
  - property: latency                   # freshness
    value: 2                            # warn when the newest row is older than 2 h
    valueExt: 6                         # fail when it is older than 6 h
    unit: h
support:
  - channel: "#orders-data-alerts"
    tool: slack
    url: ${ORDERS_SLACK_WEBHOOK}
```

## Step 3: Connections, environments and alerts

```yaml
contracts:
  path: contracts

connections:
  main:
    type: sqlserver
    host: ${MSSQL_HOST}
    port: 1433
    database: ${MSSQL_DATABASE}
    trusted_connection: 'yes'   # Windows authentication: no user or password in config
    encrypt: 'yes'

meta:
  schema: odcr_meta

environment: ${ODCR_ENV:-prod}
policies:
  dev:  {mode: observe}
  test: {mode: observe}
  prod: {mode: enforce}

schema_checks:
  missing_columns: error
  type_mismatch: error
  extra_columns: warning

notifications:
  notify_on: [fail, warn]
  platform_team:
    - type: email
      to: [data-platform@example.com]
```

With `trusted_connection`, odcr connects as the account the Airflow worker runs under: grant it read access to the
sources and write access to the `odcr_meta` schema. On Linux workers Windows authentication goes through Kerberos,
so the worker needs a ticket for the service account (a keytab with `kinit`, or Airflow's Kerberos ticket renewer).
See [SQL Server](../adapters/sqlserver.md).

## Step 4: Add the gate to the DAG

```python
from datetime import datetime

from airflow import DAG
from airflow.operators.bash import BashOperator
from odcr.integrations.airflow import OdcrContractOperator, OdcrReconcileOperator

CFG = "/opt/airflow/dags/odcr/odcr.yaml"

with DAG("orders_daily", start_date=datetime(2026, 12, 1), schedule="@daily", catchup=False):
    load = BashOperator(task_id="load_orders",
                        bash_command="python load_orders.py --load-id {{ ds_nodash }}")
    gate = OdcrContractOperator(task_id="orders_contract_gate", config_path=CFG, contract_id="orders",
                                batch_id="{{ ds_nodash }}", where="load_id = '{{ ds_nodash }}'")
    reconcile = OdcrReconcileOperator(task_id="orders_reconcile", config_path=CFG,
                                      spec_path="/opt/airflow/dags/odcr/reconciliations/orders.recon.yaml",
                                      batch_id="{{ ds_nodash }}")
    transform = BashOperator(task_id="dbt_build", bash_command="dbt build -s orders+")
    load >> gate >> reconcile >> transform
```

- **Scope to the batch** with `where`: full-table checks get slow and let a bad batch hide inside a good table.
- **Land, gate, publish** (write-audit-publish): a failed gate then leaves nothing to roll back.
- **Keep your dbt tests**: they check the logic of your models; the gate checks what the source delivered.
  See [odcr and dbt tests](../concepts/odcr-and-dbt.md).
- **Late data**: `window="order_date:{{ ds }}"` with `grace="2h"` keeps a short day a warning until late data has had
  time to arrive.

## Step 5: Roll out in observe mode, then enforce

1. **Observe (2 to 4 weeks)**: keep `status: draft`. Every check runs and owners get alerts; the task never fails.
2. **Tune** the rules and the sources with the producing team.
3. **Enforce**: `status: active`. Production stops on a broken contract; dev and test keep observing.

See [Stop or alert](../concepts/stop-or-alert.md).

## Step 6: Scale to every source

```python
SOURCES = {
    "orders":    {"schedule": "@daily",  "load": "python load_orders.py"},
    "customers": {"schedule": "@daily",  "load": "python load_customers.py"},
    "payments":  {"schedule": "@hourly", "load": "python load_payments.py"},
}

for name, src in SOURCES.items():
    with DAG(f"ingest_{name}", start_date=datetime(2026, 12, 1), schedule=src["schedule"], catchup=False):
        load = BashOperator(task_id="load", bash_command=src["load"] + " --load-id {{ ts_nodash }}")
        gate = OdcrContractOperator(task_id="contract_gate", config_path=CFG, contract_id=name,
                                    batch_id="{{ ts_nodash }}", where="load_id = '{{ ts_nodash }}'")
        load >> gate
```

A new source is a new contract file and one line in `SOURCES`. In CI, `odcr lint` rejects invalid contracts and
`odcr diff --base origin/main` rejects breaking changes without a new major version.

For CDC and streaming sources, see [CDC, Event Hubs and Kafka](../concepts/when-data-lands.md#cdc-event-hubs-and-kafka).
