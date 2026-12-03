# Contracts across layers: bronze, silver, gold and data products

A contract is not only for ingestion. Each layer of a lakehouse or warehouse makes a different promise, and each
promise can have its own contract and its own gate. The last one, on gold, is the contract your consumers rely on:
the **data product contract**.

```mermaid
flowchart LR
  SRC[(Sources)] --> B[("Bronze / staging<br/>raw batches")]
  B --> GB{{"Source contract<br/>producer's promise"}}
  GB -- pass --> S[("Silver<br/>cleaned, conformed")]
  S --> GS{{"Silver contract<br/>platform's promise"}}
  GS -- pass --> G[("Gold<br/>data products")]
  G --> GG{{"Data product contract<br/>promise to consumers"}}
  GG -- pass --> C["Business users, reports,<br/>other teams, partners"]
  GB -- fail --> A1[alert source team]
  GS -- fail --> A2[alert platform team]
  GG -- fail --> A3["alert product owner,<br/>nothing published"]
```

| Layer | Contract | Owner | What it checks | Typical severity |
| --- | --- | --- | --- | --- |
| **Bronze / staging** | source contract | the team that produces the source | schema drift, required columns, valid values, freshness of the source, volume against earlier loads | stop the load |
| **Silver** | conformed contract | the data platform team | unique business keys after merging (CDC), types and units conformed, referential checks, no lost rows from bronze | stop the transformation |
| **Gold / data product** | data product contract | the data product owner | business rules and totals, the SLA promised to consumers, classification ceiling, a stable, versioned schema | stop publishing |

Each gate uses the same command; only the contract and the stage change.

## A data product contract

A gold contract is written for the consumer: what the product is, who owns it, how fresh it is, what may be in
it and how it may change.

```yaml
apiVersion: v3.2.0
kind: DataContract
id: customer_revenue_monthly
name: Customer revenue per month
version: 2.1.0                      # major version = breaking change for consumers
status: active
domain: finance
description:
  purpose: Revenue per customer and month for finance reporting and sales planning.
  usage: Read from gold.customer_revenue_monthly; one row per customer and month.
schema:
  - name: customer_revenue_monthly
    physicalName: gold.customer_revenue_monthly
    properties:
      - name: customer_id
        logicalType: integer
        required: true
        classification: internal
      - name: month
        logicalType: date
        required: true
        classification: internal
      - name: revenue_sek
        logicalType: number
        required: true
        classification: confidential
        quality:
          - metric: nullValues
            unit: percent
            arguments: {comparedTo: previousRuns}
            mustBeLessOrEqualTo: 1
    quality:
      - name: one_row_per_customer_month
        type: sql
        query: >
          SELECT COUNT(*) FROM (SELECT customer_id, month FROM gold.customer_revenue_monthly
          GROUP BY customer_id, month HAVING COUNT(*) > 1) d
        mustBe: 0
      - metric: rowCount
        arguments: {comparedTo: previousRuns}
        mustBeBetween: [90, 120]
slaDefaultElement: customer_revenue_monthly.month
slaProperties:
  - property: latency
    value: 1
    valueExt: 2
    unit: d                         # published by the next working day
customProperties:
  - property: odcr.maxClassification
    value: confidential             # nothing restricted may be in this product
support:
  - channel: "#finance-data-products"
    tool: slack
    url: ${FINANCE_SLACK_WEBHOOK}
```

What makes it a product contract rather than a pipeline check:

- **the promise to consumers** is explicit: description, owner, freshness in `slaProperties`;
- **the classification ceiling** stops restricted columns from ever being published
  ([Sharing data](sharing-data.md));
- **the version** means something: `odcr diff` in CI fails a breaking change (a removed column, a changed type, a
  looser SLA) unless the major version goes up, so consumers are never surprised;
- **consumers can be in `support`**, so the teams that read the product hear about a late or broken release.

## Running the gates per layer

In Airflow, each layer's task is followed by its gate. `pipeline` and `stage` record a checkpoint per batch, so
the batch can be followed through all layers:

```python
from odcr.integrations.airflow import OdcrContractOperator

CFG = "/opt/airflow/dags/odcr/odcr.yaml"
BATCH = "{{ ds_nodash }}"

bronze_gate = OdcrContractOperator(task_id="bronze_gate", config_path=CFG, contract_id="orders",
                                   batch_id=BATCH, where=f"load_id = '{BATCH}'",
                                   pipeline="orders", stage="bronze")
silver_gate = OdcrContractOperator(task_id="silver_gate", config_path=CFG, contract_id="orders_silver",
                                   batch_id=BATCH, where=f"load_id = '{BATCH}'",
                                   pipeline="orders", stage="silver")
product_gate = OdcrContractOperator(task_id="product_gate", config_path=CFG,
                                    contract_id="customer_revenue_monthly", batch_id=BATCH,
                                    pipeline="orders", stage="gold")

load >> bronze_gate >> to_silver >> silver_gate >> to_gold >> product_gate >> publish
```

The same works as Databricks job tasks or dbt steps: run the gate after each layer's build.

```bash
odcr trace --pipeline orders --batch-id 20261201      # rows per layer, and where rows were lost
```

```mermaid
flowchart LR
  B["bronze<br/>10,000 rows"] --> S["silver<br/>10,000 rows"] --> G["gold<br/>9,400 rows"]
  G -. "trace flags a drop<br/>between silver and gold" .- T[odcr trace]
```

## Contracts owned by different teams

The bronze source contract and the silver or gold data product contracts often live in **different
repositories or Azure DevOps projects**, owned and reviewed by different teams. Each pipeline can point at its own
repository, and a job that runs every layer (one Airflow DAG from bronze to gold) can list both repositories under
`contracts:` in `odcr.yaml`. Results land in the same meta tables, so `odcr trace` still follows a batch across
layers. See [Contracts in several repositories](contract-repository.md#contracts-in-several-repositories).

## Where to start

Most teams start at bronze, because that is where outside data enters. Add the gold contract next for the
products that have the most consumers, and fill in silver when the transformations themselves become the source of
problems. Every contract can start in [observe mode](stop-or-alert.md) and be enforced once it is tuned.
