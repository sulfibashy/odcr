# Stop or alert: policies

Not every breach should stop a pipeline. A rule of thumb:

| Stop the pipeline (`error`) | Only alert (`warning`) |
| --- | --- |
| consumers would get **wrong or incomplete** data | the data is **degraded but still usable** |
| a column consumers use is missing or changed type | a new column appeared that nobody uses yet |
| required values missing, duplicate keys | a few NULLs in an optional field |
| source and target do not reconcile | volume drifting from the usual |
| freshness beyond what consumers can accept | freshness slipping, still within the SLA |

The decision belongs to the **contract's owners** — producer and consumers together — not to the pipeline code. odcr
gives them three levers.

## 1. Severity per rule

Every quality rule has `severity: error` (default) or `warning`. Some rules have both levels:

```yaml
quality:
  - metric: nullValues
    mustBeLessOrEqualTo: 1
    unit: percent
    severity: warning          # alert above 1 % ...
  - metric: nullValues
    mustBeLessOrEqualTo: 5
    unit: percent              # ... stop above 5 %
slaProperties:
  - property: latency
    value: 2                   # alert after 2 h
    valueExt: 6                # stop after 6 h
    unit: h
```

## 2. Severity of the schema checks

| Schema check | Default | When to change it |
| --- | --- | --- |
| `missing_columns` | `error` | `warning` for columns consumers can live without |
| `type_mismatch` | `error` | `warning` while a type migration is under way |
| `extra_columns` | `warning` | `error` for strict interfaces (regulatory, external feeds); `ignore` for wide, evolving tables |

Set the defaults in `odcr.yaml`, and override them per contract with ODCS `customProperties`:

```yaml
# odcr.yaml
schema_checks:
  missing_columns: error
  type_mismatch: error
  extra_columns: warning
```

```yaml
# a contract for a strict, external feed
customProperties:
  - property: odcr.extraColumns    # odcr.missingColumns | odcr.typeMismatch | odcr.extraColumns
    value: error                   # error | warning | ignore
```

## 3. Mode: enforce or observe

In **observe** mode every check runs, results are logged and owners are alerted, but nothing stops the pipeline:
failures are reported as warnings marked *"observe mode, would stop the pipeline"*, and the exit code is always 0.

```text
Contract orders v1.0.0 batch=42: WARN [observe mode (contract status draft): reports only, never stops the pipeline]
  orders: WARN (4 rows, 0 failed, 3 warnings)
    - [warning] orders.order_id.unique: expected 0, got 1 (observe mode, would stop the pipeline)
```

Use it to **roll out a new contract**: run it in observe mode for a few weeks, see what it would have stopped, tune
the rules, then switch it to enforce. And for **dev and test environments**, where alerts help and stops do not.

The mode is chosen in this order:

1. `odcr run --mode observe|enforce` (or `run_contract(..., mode=...)`)
2. the contract: `customProperties: [{property: odcr.mode, value: observe}]`
3. the contract's ODCS `status`: `draft` or `proposed` run in observe mode, `active` is enforced
4. the environment's policy in `odcr.yaml`
5. enforce

```mermaid
flowchart LR
    D[status: draft<br/>observe] -- "a few weeks,<br/>rules tuned" --> A[status: active<br/>enforce]
```

## Policies per environment

```yaml
# odcr.yaml
environment: ${ODCR_ENV:-prod}      # set ODCR_ENV=dev on developer machines and dev pipelines
policies:
  dev:  {mode: observe}
  test: {mode: observe}
  prod:
    mode: enforce
    fail_on_warn: false             # true: warnings stop the pipeline too
    schema_checks:                  # stricter or looser than the defaults, in this environment only
      extra_columns: warning
```

`odcr run --fail-on-warn` makes warnings blocking for one run. Observe mode never blocks, whatever the flags.

## What a stop does

When a run fails in enforce mode: the exit code is `1`, so the orchestrator stops the next step; the batch is
written to `quarantine_log` (unless `on_fail: log`); the contract's owners and the platform team are notified. The
failed batch stays where it landed, so it can be fixed and re-checked with the same `--batch-id`.
