# Luigi

A contract gate is a Task that downstream tasks `require()`: if the contract is broken the task fails and nothing
downstream runs.

```bash
pip install luigi odcr-postgres
```

```python
import luigi
from odcr.integrations.luigi import OdcrContractTask, OdcrReconcileTask

class Transform(luigi.Task):
    day = luigi.DateParameter()

    def requires(self):
        return OdcrContractTask(config_path="odcr/odcr.yaml", contract_id="orders",
                                batch_id=str(self.day), where=f"load_id = '{self.day}'")

    def run(self): ...
```

A passed check writes a JSON marker with the result in `marker_dir` (default `.odcr/luigi`), so Luigi does not
re-check a batch that already passed. Delete the marker to check it again.

Parameters: `contract_id` or `contract_path`, `connection`, `batch_id`, `where`, `window`, `grace`, `mode`,
`fail_on_warn`, `marker_dir`. `OdcrReconcileTask` takes `spec_path` and `batch_id`.
