# Prefect

Tasks for Prefect 2 and 3: a broken contract fails the task and the flow; every run publishes a Markdown artifact.

```bash
pip install prefect odcr-snowflake
```

```python
from prefect import flow, task
from odcr.integrations.prefect import odcr_contract_gate, odcr_reconcile

@task
def load_orders(day: str): ...

@task
def transform(day: str): ...

@flow
def orders(day: str):
    load_orders(day)
    odcr_contract_gate("odcr/odcr.yaml", contract_id="orders", batch_id=day, where=f"load_id = '{day}'")
    odcr_reconcile("odcr/odcr.yaml", "odcr/reconciliations/orders.recon.yaml", batch_id=day)
    transform(day)
```

`odcr_contract_gate` options: `contract_path`, `connection`, `window` and `grace`
([late data](../concepts/freshness-and-completeness.md)), `mode` (`observe` never fails the task), `pipeline`
(records a checkpoint), `fail_on_warn`, `artifact` (default on). It returns the run as a dict.

The artifact (key `odcr-<contract>`) shows the status of every check in the Prefect UI.
