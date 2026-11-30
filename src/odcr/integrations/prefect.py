"""Prefect 2 / 3: contract gates as tasks. Install Prefect separately.

    from prefect import flow
    from odcr.integrations.prefect import odcr_contract_gate, odcr_reconcile

    @flow
    def orders(day: str):
        load_orders(day)
        odcr_contract_gate("odcr/odcr.yaml", contract_id="orders", batch_id=day, where=f"load_id = '{day}'")
        transform(day)

A broken contract fails the task (and the flow); every run also publishes a Markdown artifact with the report.
"""

from __future__ import annotations

import re
from typing import Any

try:
    from prefect import task
    from prefect.artifacts import create_markdown_artifact
except ImportError as exc:  # pragma: no cover
    raise ImportError("odcr.integrations.prefect needs Prefect: pip install prefect") from exc

from .core import check, contract_gate, markdown, reconcile_gate


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", text.lower()).strip("-") or "odcr"


def _artifact(result: Any, key: str) -> None:
    try:
        create_markdown_artifact(markdown(result), key=_key(key), description=result.summary().splitlines()[0])
    except Exception:  # noqa: BLE001 - no Prefect API (e.g. tests without a server): the report is in the logs
        pass


@task(name="odcr contract gate", task_run_name="odcr {contract_id}")
def odcr_contract_gate(config_path: str, contract_id: str | None = None, *, contract_path: str | None = None,
                       connection: str = "main", batch_id: str | None = None, where: str | None = None,
                       window: str | None = None, grace: str | None = None, mode: str | None = None,
                       pipeline: str | None = None, fail_on_warn: bool = False, artifact: bool = True) -> dict[str, Any]:
    """Check a batch against its contract; the task fails when the contract is broken (enforce mode)."""
    result = contract_gate(config_path, contract_id=contract_id, contract_path=contract_path, connection=connection,
                           batch_id=batch_id, where=where, window=window, grace=grace, mode=mode, pipeline=pipeline)
    print(result.summary())
    if artifact:
        _artifact(result, f"odcr-{contract_id or 'contract'}")
    check(result, fail_on_warn)
    return result.to_dict()


@task(name="odcr reconcile")
def odcr_reconcile(config_path: str, spec_path: str, *, batch_id: str | None = None, connection: str = "main",
                   artifact: bool = True) -> dict[str, Any]:
    """Reconcile source and target; the task fails on any difference."""
    result = reconcile_gate(config_path, spec_path=spec_path, batch_id=batch_id, connection=connection)
    print(result.summary())
    if artifact:
        _artifact(result, f"odcr-recon-{result.recon_id}")
    check(result)
    return {"run_id": result.run_id, "status": result.status}
