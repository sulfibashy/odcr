# Dagster

Contracts become **asset checks**: the result shows next to the asset in the Dagster UI, and a broken contract stops
downstream assets.

```bash
pip install dagster odcr-postgres          # in the Dagster code location
```

```python
from dagster import Definitions, DailyPartitionsDefinition, asset
from odcr.integrations.dagster import odcr_asset_check

daily = DailyPartitionsDefinition(start_date="2026-01-01")

@asset(partitions_def=daily)
def orders(context):
    ...  # load the day's orders

orders_contract = odcr_asset_check(
    orders,
    config_path="odcr/odcr.yaml",
    contract_id="orders",
    connection="main",
    batch_id=lambda ctx: ctx.partition_key,                       # any value, or a function of the context
    where=lambda ctx: f"load_id = '{ctx.partition_key}'",
)

defs = Definitions(assets=[orders], asset_checks=[orders_contract])
```

| odcr result | Asset check | Downstream assets |
| --- | --- | --- |
| pass | passed | run |
| warnings, or any failure in [observe mode](../concepts/stop-or-alert.md) | failed, severity WARN | run |
| contract broken (enforce mode) | failed, severity ERROR | blocked (`blocking=True`, the default) |

Each evaluation carries metadata: contract, version, batch, status, mode, rows checked, checks failed and warned, and
a Markdown report of every check.

Other options: `contract_path` (a file instead of the repository), `window` and `grace`
([late data](../concepts/freshness-and-completeness.md)), `mode`, `objects`, `fail_on_warn`, `blocking`, `name`.

## Op-based jobs

```python
from dagster import job
from odcr.integrations.dagster import odcr_contract_op, odcr_reconcile_op

gate = odcr_contract_op(config_path="odcr/odcr.yaml", contract_id="orders")
recon = odcr_reconcile_op(config_path="odcr/odcr.yaml", spec_path="odcr/reconciliations/orders.recon.yaml")

@job
def orders_job():
    gate()
```

Launch with config `{"ops": {"odcr_orders": {"config": {"batch_id": "42", "where": "load_id = '42'"}}}}`; a broken
contract raises `dagster.Failure`.
