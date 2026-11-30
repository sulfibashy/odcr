# Reconciliation

Does the target hold exactly what the source sent, for this batch? Source and target can be on different
platforms (Oracle to Snowflake, SQL Server to Databricks, files in ADLS to PostgreSQL).

```yaml
kind: Reconciliation
id: orders-oracle-to-databricks
contract: orders
source: {connection: oracle_erp, object: sales.orders, where: "load_id = '{batch_id}'"}
target: {connection: lakehouse, object: bronze.orders, where: "load_id = '{batch_id}'"}
checks:
  - type: rowCount
  - type: sum
    column: amount
    tolerance: 0.01            # or tolerancePercent: 0.1
  - type: distinctCount
    column: customer_id
  - type: max
    column: order_date
  - type: missingKeys          # lists keys missing on either side
    column: order_id
```

```bash
odcr reconcile reconciliations/orders.recon.yaml --batch-id 42
```

Check types: `rowCount`, `sum`, `min`, `max`, `distinctCount`, `nullCount`, `emptyCount`, `missingKeys`. Use
`sourceColumn` / `targetColumn` when names differ. Results go to `reconciliation_runs` and
`reconciliation_results`.

## Per-partition fingerprints

One total per batch can hide problems: a row lost in one partition and a duplicate in another cancel out in the
row count; rounding differences cancel out in a large sum. With `partitionBy`, every check is compared **per
partition value** — a fingerprint of rows, sums, distinct keys, NULLs and empty strings for each day, region or
file — and the result names the partitions that differ:

```yaml
kind: Reconciliation
id: orders-erp-to-lake
partitionBy: order_date          # or {source: ORDER_DT, target: order_date} when the names differ
source: {connection: erp, object: sales.orders, where: "load_id = '{batch_id}'"}
target: {connection: lake, object: bronze.orders, where: "load_id = '{batch_id}'"}
checks:
  - type: rowCount
  - type: sum
    column: amount               # tolerance 0: per partition, scale drift shows up
  - type: distinctCount
    column: customer_id
  - type: nullCount
    column: customer_name
  - type: emptyCount
    column: customer_name
  - type: missingKeys            # still compared over the whole batch
    column: order_id
```

```text
Reconciliation orders-erp-to-lake batch=42: FAIL
  - [failed] rowCount: source=31 partitions target=31 partitions diff=1 (1 of 31 partitions differ: 2026-11-03: source 4, target 3)
  - [failed] sum(amount): source=31 partitions target=31 partitions diff=2 (2 of 31 partitions differ: 2026-11-02: source 35.25, target 35.3; 2026-11-03: source 30, target 22)
  - [failed] emptyCount(customer_name): ... (1 of 31 partitions differ: 2026-11-01: source 0, target 1)
  - [ok] nullCount(customer_name): ... (all 31 partitions match)
```

Each side runs **one `GROUP BY` query** with all the measures, so it is cheap even on large tables. Partition
values are compared across engines in one form: a `DATE` from PostgreSQL and a midnight `DATE`/`TIMESTAMP` from
Oracle both become `2026-11-27`; `42`, `42.0` and `Decimal('42')` become `42`; `CHAR` padding is removed. The first
20 differing partitions are also stored as separate rows in `reconciliation_results`
(`check_id` like `rowCount[order_date=2026-11-03]`), so they can be queried later.

## NULL versus empty string

Engines disagree about empty strings: **Oracle stores `''` as NULL**, SQL Server, PostgreSQL, MySQL, Snowflake and
Databricks keep them apart, and file formats and loaders differ (an empty CSV field may load as either). Moving data
between them silently turns one into the other, and both still pass a `rowCount` or `sum` check.

Compare both on the text columns that matter:

```yaml
  - type: nullCount
    column: customer_name
  - type: emptyCount             # '' and blank values ('   ')
    column: customer_name
```

If the source has 120 empty strings and the target 120 more NULLs, the load converted them. Decide which one the
contract wants and say so in it: a `missingValues` rule (`arguments: {missingValues: [null, '']}`) treats both as
missing.

## Decimal scale drift

`NUMBER(18,4)` in the source and `DECIMAL(18,2)` in the target round every value. Over a whole batch the rounding
can cancel out; per partition it rarely does. Use `sum` with the default tolerance of 0 together with
`partitionBy`. (The contract's schema check compares logical types, so it does not see a narrower scale.)
