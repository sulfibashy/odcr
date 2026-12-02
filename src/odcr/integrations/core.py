"""The quality gate every orchestrator integration shares: Airflow, Dagster, Prefect, Luigi, Flyte, Mage, ...

    from odcr.integrations.core import contract_gate

    result = contract_gate("/opt/odcr/odcr.yaml", contract_id="orders", batch_id="2026-11-27",
                           where="load_id = '2026-11-27'")
    if result.blocks():            # contract broken, enforce mode: stop the pipeline
        raise RuntimeError(result.summary())

The same steps as `odcr run`: the meta connection, the contract repository (folder or Git), the environment
policy (enforce / observe), notifications and checkpoints.
"""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from typing import Any

from ..adapters import get_adapter
from ..config import Config, load_config
from ..contract import Contract, load_contract
from ..reconcile import ReconResult, load_reconciliation, run_reconciliation
from ..repository import ContractRepository
from ..runner import RunResult, run_contract


class ContractBroken(RuntimeError):
    """Raised by the integrations when a run should stop the pipeline."""

    def __init__(self, result: RunResult | ReconResult):
        super().__init__(result.summary())
        self.result = result


def _config(config: Config | str | Path | None) -> Config:
    return config if isinstance(config, Config) else load_config(str(config) if config else None)


def _contract(config: Config, contract_id: str | None, contract_path: str | None,
              contracts: str | None, contracts_ref: str | None) -> Contract:
    if contract_path:
        return load_contract(contract_path)
    if not contract_id:
        raise ValueError("give contract_id or contract_path")
    return ContractRepository.from_config(config, contracts, contracts_ref).get(contract_id)


def contract_gate(config: Config | str | Path | None = None, *, contract_id: str | None = None,
                  contract_path: str | None = None, connection: str = "main", batch_id: str | None = None,
                  where: str | None = None, objects: list[str] | None = None, window: str | None = None,
                  grace: str | None = None, mode: str | None = None, pipeline: str | None = None,
                  stage: str | None = "ingestion", contracts: str | None = None, contracts_ref: str | None = None,
                  send_notifications: bool = True, max_classification: str | None = None) -> RunResult:
    """Check a batch (or a window, or the whole object) against its contract, exactly like `odcr run`.

    `config` is an odcr.yaml path or a Config; contracts come from its repository (`contracts` / `contracts_ref`
    override it, like --contracts / --contracts-ref). Use `result.blocks(fail_on_warn)` to decide whether to stop.
    """
    cfg = _config(config)
    contract = _contract(cfg, contract_id, contract_path, contracts, contracts_ref)
    with ExitStack() as stack:
        data = stack.enter_context(get_adapter(cfg.connection(connection)))
        meta = data
        if cfg.meta_connection and cfg.meta_connection != connection:
            meta = stack.enter_context(get_adapter(cfg.connection(cfg.meta_connection)))
        return run_contract(contract, data, cfg, batch_id=batch_id, where=where, objects=objects,
                            pipeline=pipeline, stage=stage if pipeline else None, meta=meta,
                            send_notifications=send_notifications, window=window, grace=grace, mode=mode,
                            max_classification=max_classification)


def reconcile_gate(config: Config | str | Path | None = None, *, spec_path: str, batch_id: str | None = None,
                   connection: str = "main", send_notifications: bool = True) -> ReconResult:
    """Reconcile source and target, exactly like `odcr reconcile`."""
    cfg = _config(config)
    recon = load_reconciliation(spec_path)
    with get_adapter(cfg.connection(recon.source.connection or connection)) as src, \
            get_adapter(cfg.connection(recon.target.connection or connection)) as tgt:
        return run_reconciliation(recon, src, tgt, cfg, batch_id=batch_id, send_notifications=send_notifications)


def check(result: RunResult | ReconResult, fail_on_warn: bool = False) -> RunResult | ReconResult:
    """Raise ContractBroken when the result should stop the pipeline; return it otherwise."""
    stop = result.blocks(fail_on_warn) if isinstance(result, RunResult) else not result.passed
    if stop:
        raise ContractBroken(result)
    return result


def markdown(result: RunResult | ReconResult) -> str:
    """A short Markdown report, for orchestrator UIs (Prefect artifacts, Dagster metadata, ...)."""
    head = result.summary().splitlines()
    lines = [f"**{head[0]}**", ""]
    lines += [f"- {line.strip().lstrip('- ')}" for line in head[1:] if line.strip()]
    return "\n".join(lines)


def metadata(result: RunResult) -> dict[str, Any]:
    """Flat key figures of a contract run."""
    objs = result.objects
    return {"contract": result.contract_id, "version": result.contract_version, "batch_id": result.batch_id,
            "status": result.status, "mode": result.mode, "rows_checked": sum(o.rows_checked or 0 for o in objs),
            "checks_failed": sum(len(o.failed) for o in objs), "checks_warned": sum(len(o.warned) for o in objs)}
