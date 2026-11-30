"""Luigi: a contract gate as a Task that downstream tasks require(). Install Luigi separately.

    import luigi
    from odcr.integrations.luigi import OdcrContractTask

    class Transform(luigi.Task):
        day = luigi.DateParameter()

        def requires(self):
            return OdcrContractTask(config_path="odcr/odcr.yaml", contract_id="orders",
                                    batch_id=str(self.day), where=f"load_id = '{self.day}'")

The task fails when the contract is broken, so Transform does not run. A passed check writes a small JSON
marker (in marker_dir), so Luigi does not re-check a batch that already passed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

try:
    import luigi
except ImportError as exc:  # pragma: no cover
    raise ImportError("odcr.integrations.luigi needs Luigi: pip install luigi") from exc

from .core import check, contract_gate, reconcile_gate


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.=-]+", "_", text)


class OdcrContractTask(luigi.Task):
    config_path = luigi.Parameter()
    contract_id = luigi.OptionalParameter(default=None)
    contract_path = luigi.OptionalParameter(default=None)
    connection = luigi.Parameter(default="main")
    batch_id = luigi.OptionalParameter(default=None)
    where = luigi.OptionalParameter(default=None)
    window = luigi.OptionalParameter(default=None)
    grace = luigi.OptionalParameter(default=None)
    mode = luigi.OptionalParameter(default=None)
    fail_on_warn = luigi.BoolParameter(default=False)
    marker_dir = luigi.Parameter(default=".odcr/luigi")

    def output(self) -> luigi.LocalTarget:
        name = _safe(f"{self.contract_id or Path(str(self.contract_path)).stem}-{self.batch_id or self.window or 'all'}")
        return luigi.LocalTarget(str(Path(self.marker_dir) / f"{name}.json"))

    def run(self) -> None:
        result = contract_gate(self.config_path, contract_id=self.contract_id, contract_path=self.contract_path,
                               connection=self.connection, batch_id=self.batch_id, where=self.where,
                               window=self.window, grace=self.grace, mode=self.mode)
        check(result, self.fail_on_warn)
        with self.output().open("w") as fh:
            json.dump(result.to_dict(), fh, default=str)


class OdcrReconcileTask(luigi.Task):
    config_path = luigi.Parameter()
    spec_path = luigi.Parameter()
    batch_id = luigi.OptionalParameter(default=None)
    connection = luigi.Parameter(default="main")
    marker_dir = luigi.Parameter(default=".odcr/luigi")

    def output(self) -> luigi.LocalTarget:
        return luigi.LocalTarget(str(Path(self.marker_dir) / _safe(f"recon-{Path(str(self.spec_path)).stem}-"
                                                                  f"{self.batch_id or 'all'}.json")))

    def run(self) -> None:
        result = reconcile_gate(self.config_path, spec_path=self.spec_path, batch_id=self.batch_id,
                                connection=self.connection)
        check(result)
        with self.output().open("w") as fh:
            json.dump({"run_id": result.run_id, "status": result.status}, fh)
