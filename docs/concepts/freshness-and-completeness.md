# Freshness, late data and completeness

Three different questions, checked in three different ways:

| Question | Example | odcr |
| --- | --- | --- |
| Is this batch **valid**? | types, NULLs, allowed values, duplicates | the contract's schema and quality rules, on every batch / micro-batch |
| Is the data **fresh**? | the newest order is at most 2 hours old | `slaProperties: latency`, on the whole table |
| Is a period **complete**? | all of yesterday's orders have arrived | `--window` with a `--grace` period, plus volume and reconciliation |

Late data is not a contract breach: a row that arrives late is still a valid row. So the contract checks run on
every batch as it lands, and completeness is judged per time window, **after the time in which late data is
expected** (the grace period).

```mermaid
flowchart LR
    B1[micro-batch] --> C[contract checks<br/>every batch]
    B2[micro-batch] --> C
    B3[late rows] --> C
    C --> T[(table)]
    T --> F[freshness<br/>newest row age]
    T --> W1[window check<br/>during grace: warn]
    T --> W2[window check<br/>after grace: fail]
    T --> R[reconcile window<br/>source vs target]
```

## Freshness: `slaProperties`

ODCS describes service levels in `slaProperties`. odcr enforces `latency` (also accepted: `freshness`) and
`retention`, using the timestamp column named in `element` or `slaDefaultElement`:

```yaml
slaDefaultElement: orders.loaded_at
slaProperties:
  - property: latency        # the newest row is at most ...
    value: 2                 # ... 2 h old: otherwise a warning
    valueExt: 6              # ... 6 h old: otherwise the check fails
    unit: h                  # s, min, h, d, w, mo, y
  - property: retention      # the oldest row is at most 7 years old
    value: 7
    unit: y
    element: orders.order_date
  - property: frequency      # not enforced: kept as documentation
    value: 1
    unit: d
```

```text
- [warning] orders.loaded_at.latency: expected newest row <= 2 h (warn), <= 6 h (fail), got 3.25 h
```

- Freshness is measured on the **whole table**, not the batch: it answers "is this table up to date now?".
- Without `valueExt`, the check fails as soon as `value` is exceeded.
- Timestamps without a time zone are read as UTC; set `timezone: Europe/Stockholm` on the connection if they
  are local time. A `date` column counts as fresh until the end of that day.
- `odcr run --no-sla` skips these checks, e.g. when re-checking an old batch.

A small scheduled job is enough to watch freshness for every table, even when nothing arrives:

```bash
odcr run --contract-id orders --object orders      # every 15 minutes, from cron / Airflow / a CronJob
```

## Completeness: event-time windows with a grace period

`--window COLUMN:START[/LENGTH]` checks one period of event time instead of one load batch:

```bash
# yesterday's orders, wherever and whenever they were loaded
odcr run --contract-id orders --window order_date:2026-11-27 --grace 2h

# one hour of events
odcr run --contract-id events --window event_ts:2026-11-27T10:00/1h --grace 15m
```

Until the window's end **plus the grace period** has passed, late rows can still arrive. During that time, failed
completeness checks (`rowCount` and volume rules) are reported as **warnings**; after it, they **fail**. All other
rules (types, NULLs, values, duplicates) fail straight away: invalid data does not become valid by waiting.

A typical schedule for a daily window:

| Time | Run | Outcome for an incomplete day |
| --- | --- | --- |
| 00:30 | `--window order_date:<yesterday> --grace 2h` | warning: "window open until 02:00 UTC, late data can still arrive" |
| 02:30 | the same command | **fail**, alert, the pipeline stops |

The batch id is recorded as `order_date:2026-11-27T00:00:00/2026-11-28T00:00:00`, so every check of a window is
visible in `odcr history`.

## Volume against history

A fixed `rowCount > 0` misses a half-loaded batch. Compare with earlier runs instead:

```yaml
quality:
  - name: orders.volume
    metric: rowCount
    arguments:
      comparedTo: previousRuns   # the average of earlier passed runs of this contract and object
      runs: 10                   # how many earlier runs (default 10)
      minRuns: 3                 # skipped until there is this much history (default 3)
    mustBeBetween: [50, 200]     # percent of the average
```

```text
- [failed] orders.volume: expected between 50% and 200% of the average of the last 10 runs, got 8% (2 rows vs an average of 25)
```

Window runs are compared with earlier windows of the same column; batch runs with earlier runs. History comes from
the `validation_runs` meta table, so it works on every platform.

## Valid but still wrong: other metrics against history

A batch can pass every fixed rule and still be wrong: a column that is usually complete is suddenly 40% NULL, or
the share of invalid values triples. `comparedTo: previousRuns` also works for `nullValues`, `missingValues`,
`duplicateValues` and `invalidValues`. The threshold then applies to the **change from the average** of earlier
runs, in the rule's unit; with `unit: percent` that is percentage points.

```yaml
properties:
  - name: customer_id
    quality:
      - name: orders.customer_null_trend
        metric: nullValues
        unit: percent
        arguments:
          comparedTo: previousRuns
          runs: 10                 # default 10
          minRuns: 3               # skipped until there is this much history (default 3)
        mustBeLessOrEqualTo: 5     # at most 5 points above its usual NULL share
        severity: warning          # start by alerting; see Stop or alert
```

```text
- [failed] orders.customer_null_trend: expected <= 5 percentage points change from the average of the last 10 runs, got 25% (+25 points from the average of 0%)
```

The check records the batch's own value, so every run builds the history for the next. Use `mustBeBetween:
[-5, 5]` to catch drops as well as rises. These rules need tuning, so roll them out in observe mode first.

## Reconciliation per window

Silent row loss (a CDC batch that never arrived, a filter in the wrong place) only shows when source and target are
compared. Reconcile the same window after the grace period:

```yaml
kind: Reconciliation
id: orders-daily
source: {connection: erp, object: sales.orders, where: "order_date = '{batch_id}'"}
target: {connection: lake, object: bronze.orders, where: "order_date = '{batch_id}'"}
checks:
  - type: rowCount
  - type: missingKeys
    column: order_id
```

```bash
odcr reconcile reconciliations/orders-daily.recon.yaml --batch-id 2026-11-27     # at 02:30, after the grace
```

## Streaming

For Kafka / Event Hubs topics and the tables a stream writes to:

- **every micro-batch**: `odcr run` on the topic, or `odcr watch --batch-column load_id` on the table — contract
  checks only;
- **every window, after the grace**: `odcr run --window event_ts:<hour>/1h --grace 15m` on the table — completeness;
- **continuously**: freshness from `slaProperties`.
