# odcr and dbt tests

dbt tests are good at what they do, and dbt also has source freshness and model contracts. So why add odcr?
In short: **dbt tests check your transformations inside one warehouse; odcr checks the edges, where data enters
and leaves the platform, on any system, with a contract the producer and the consumer can both read.** Most teams
are best served by both.

Neither tool moves data. dbt transforms data that is already in the warehouse; odcr checks data wherever it is.

## Where each one fits

```mermaid
flowchart LR
  F[("Files in ADLS / S3")] --> G1{{"odcr<br/>before loading"}}
  K[("Kafka / Event Hubs")] --> G2{{"odcr<br/>on the topic"}}
  DB[("Source systems<br/>Oracle, Db2, SQL Server")] --> L[Load]
  G1 --> L
  L --> G3{{"odcr gate<br/>on the batch"}}
  G3 --> D["dbt build<br/>models + dbt tests"]
  D --> G4{{"odcr product gate<br/>before publishing"}}
  G4 --> C["Consumers,<br/>exports, partners"]
  DB -. "odcr reconcile<br/>source vs target" .- D
```

dbt tests sit in the middle, on the models dbt builds. odcr sits at every edge: before and after loading, on
topics, between systems and before anything is published.

## Side by side

| | dbt tests | odcr |
| --- | --- | --- |
| **What it checks** | models and sources in the warehouse dbt connects to | tables, views, files in ADLS / S3 / GCS, Kafka and Event Hubs topics, MongoDB and Cosmos DB, on [27 platforms](../adapters/index.md) |
| **When** | during `dbt build`, after data is loaded | before loading (files), right after loading (the batch), on streams, and before publishing |
| **Who can run it** | dbt projects | any pipeline: Airflow, Dagster, Prefect, ADF, Databricks, SSIS, Informatica, Ab Initio, cron, a shell |
| **The definition** | dbt YAML, inside the dbt project | an [ODCS](https://github.com/bitol-io/open-data-contract-standard) contract: an open Linux Foundation standard, in a contract repository shared with producers, consumers and catalogs |
| **Across systems** | one connection per test | [reconciliation](reconciliation.md) between platforms, e.g. Oracle → Snowflake, ADLS files → Databricks, per batch and partition |
| **Scope** | usually the whole table (a `where` can narrow it) | the batch that just arrived, an event-time window with a grace period, or a micro-batch |
| **Stop or alert** | test severity, warn or error | [observe or enforce](stop-or-alert.md) per contract and per environment, severity per rule and per schema check |
| **Who hears about it** | whoever reads the dbt run | the producing team from the contract's `support`, and the platform team |
| **History and trends** | results per run (`store_failures`); anomalies need packages | every check of every run in meta tables on the platform, row counts and NULL rates against earlier runs, a batch traced across layers |
| **Shared data** | model contracts and versions for dbt models | a [classification ceiling](sharing-data.md) for exports and products, and `odcr diff` for breaking changes in any contract |

## Scenarios where dbt tests cannot help

1. **A partner drops a CSV with a missing column.** odcr checks the file in ADLS before it is loaded, so nothing
   reaches the warehouse. dbt only sees it after it is loaded.
2. **An SSIS, Informatica or ADF pipeline loads SQL Server.** There is no dbt run to attach tests to; the pipeline
   calls `odcr run` and stops on its exit code.
3. **Rows go missing between Oracle and the lakehouse.** Every test inside the target passes, because the missing
   rows are simply not there. `odcr reconcile` compares both sides.
4. **The source team wants to know what they promised.** They do not use dbt. The ODCS contract is one file they
   review and sign off, and its alerts go to them.
5. **A Kafka topic or Event Hub carries the data.** odcr checks the content of the topic itself (values, duplicates,
   freshness, volume) before or without it landing in a table.
6. **A data product goes to another department or a partner.** odcr refuses restricted columns and breaking
   contract changes, whichever tool built the product.

## Using both

dbt tests stay where they are: on the logic of your models. odcr gates the edges.

```python
load >> source_gate >> dbt_build >> product_gate >> publish
```

```bash
odcr run --contract-id orders --batch-id "$LOAD_ID" --where "load_id = '$LOAD_ID'" \
  && dbt build -s orders+ \
  && odcr run --contract-id customer_revenue_monthly --stage gold
```

What to put where:

| Check | Best in |
| --- | --- |
| join logic, business calculations, model relationships | dbt tests |
| schema and values of what a source delivers | odcr, at bronze |
| freshness and volume of a source | odcr (row counts and NULL rates against history) or dbt source freshness |
| nothing lost between systems | odcr reconcile |
| what consumers are promised, and what may leave the platform | odcr, on the data product |

## Other data quality tools

Great Expectations and Soda define checks in their own formats and are strong at profiling and broad check
libraries. odcr's focus is different: it enforces the open ODCS contract directly, as a per-batch gate in
production pipelines, with observe mode, policies per environment, late-data windows, reconciliation across
platforms and contract versioning. If you already use one of them, odcr can run next to it at the edges.
