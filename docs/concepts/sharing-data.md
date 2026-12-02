# Sharing data: data products and exports

A contract does not care which way the data flows. The same gate that stops a bad batch on the way **in** can
stop a bad data product or export on the way **out**, before business users, other teams or partners see it.

| Question consumers ask | How odcr answers it |
| --- | --- |
| Is this batch correct? | The contract gate on the output table, view or exported file, before you publish it |
| Did everything arrive? | Reconciliation between the product (or source) and the export |
| Is it fresh? | Freshness from `slaProperties`: the promise you make to consumers, checked on every run |
| Can I see this column? | A classification ceiling: nothing above it may leave the platform |
| Will my reports break? | `odcr diff` in CI: breaking changes need a new major version |

## Gate before you publish

```mermaid
flowchart LR
  T["transform<br/>(dbt, Spark, SQL)"] --> P[("data product or<br/>export file")]
  P --> G{{"contract gate<br/>quality, SLA,<br/>classification ceiling"}}
  G -- pass --> PUB["publish to business users,<br/>teams or partners"]
  G -- fail --> A["nothing is published<br/>owners alerted"]
  SRC[(source)] -. "reconcile" .- P
```

Run the gate after the transformation and before the step that publishes or refreshes what consumers read:

```python
from odcr.integrations.airflow import OdcrContractOperator

publish_gate = OdcrContractOperator(
    task_id="orders_product_gate",
    config_path="/opt/airflow/dags/odcr/odcr.yaml",
    contract_id="orders_product",
    batch_id="{{ ds_nodash }}",
    stage="publish",
    max_classification="internal",      # this product is for the whole company
)
transform >> publish_gate >> publish
```

For an export to files (CSV or Parquet on a share, S3 or ADLS), point the contract at the exported files with the
`files` connector and gate the file itself before it is handed over.

## Classification: what may leave the platform

Mark each column of a contract with an ODCS `classification`:

```yaml
properties:
  - name: order_id
    logicalType: integer
    classification: internal
  - name: customer_name
    logicalType: string
    classification: restricted
```

A contract for shared data says how sensitive it may be, with `odcr.maxClassification` (or
`odcr run --max-classification LEVEL`, or `max_classification=` in the Airflow, Dagster and Prefect integrations):

```yaml
customProperties:
  - property: odcr.maxClassification
    value: internal
```

With a ceiling, every run of that contract checks that:

- every column in the data is classified **at or below** the ceiling (`[failed] orders.customer_name.classification:
  expected classification at most internal, got restricted`);
- there are **no columns outside the contract**: nobody has classified them, so they must not be shared. This is
  an error even where extra columns are normally only warnings;
- columns without a classification are reported as warnings, so they get classified.

`odcr lint` also rejects a contract that sets a ceiling and lists a column above it.

The ladder, least sensitive first, is `public`, `internal`, `confidential`, `restricted`. Use your organisation's
own names in `odcr.yaml`:

```yaml
classification_levels: [open, internal, confidential, strictly confidential]
```

## Breaking changes: `odcr diff`

Consumers build reports and integrations on a contract. Changing it in a way that weakens the promise breaks them,
so `odcr diff` compares two versions and fails when a breaking change comes without a new major version:

```bash
odcr diff contracts --base origin/main          # every contract against the target branch (CI)
odcr diff old/orders.odcs.yaml contracts/orders.odcs.yaml
```

```text
contracts/orders.odcs.yaml
Contract 1.2.0 -> 1.3.0: 2 breaking, 1 minor, 0 info
  [breaking] orders.customer_id: column removed
  [breaking] orders.status: rule 'status_valid' allows new values ['REFUNDED']
  [minor] orders.channel: column added
  error: 2 breaking change(s) need a new major version (1.2.0 -> 2.0.0)
```

| Breaking (new major version) | Minor (new minor version) |
| --- | --- |
| object or column removed | object or column added |
| physical name or type changed | `required`, `unique` or `primaryKey` added |
| `required`, `unique` or `primaryKey` dropped | quality rule added, or allowed values removed |
| quality rule removed, or a rule turned into a warning | column classified, or made less sensitive |
| new allowed values | freshness or retention promise tightened |
| column classified as more sensitive | |
| freshness or retention promise loosened | |

`odcr init` adds `odcr diff` to the pull-request pipelines it generates for GitHub Actions and Azure DevOps.

## What odcr does not do

odcr checks data; it does not copy it. The export itself stays in Airflow, Azure Data Factory, Databricks or
whatever moves your data today, and odcr gates it.
