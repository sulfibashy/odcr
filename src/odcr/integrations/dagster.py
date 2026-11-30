"""Dagster: contracts as asset checks (and ops for op-based jobs). Install Dagster separately.

    from dagster import Definitions, asset
    from odcr.integrations.dagster import odcr_asset_check

    @asset
    def orders(): ...

    orders_contract = odcr_asset_check(orders, config_path="odcr/odcr.yaml", contract_id="orders",
                                       where=lambda ctx: f"load_id = '{ctx.partition_key}'")

    defs = Definitions(assets=[orders], asset_checks=[orders_contract])

The check shows next to the asset in the Dagster UI, with the run's figures and report as metadata. A broken
contract fails the check with ERROR severity and, with blocking=True (default), stops downstream assets;
warnings (and observe mode) fail it with WARN severity, which never blocks.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

try:
    import dagster as dg
except ImportError as exc:  # pragma: no cover
    raise ImportError("odcr.integrations.dagster needs Dagster: pip install dagster") from exc

from .core import check, contract_gate, markdown, metadata, reconcile_gate

Value = str | Callable[[Any], str | None] | None


def _value(v: Value, context: Any) -> str | None:
    return v(context) if callable(v) else v


def odcr_asset_check(asset: Any, *, config_path: str, contract_id: str | None = None,
                     contract_path: str | None = None, connection: str = "main", name: str | None = None,
                     batch_id: Value = None, where: Value = None, window: Value = None, grace: str | None = None,
                     mode: str | None = None, objects: list[str] | None = None, blocking: bool = True,
                     fail_on_warn: bool = False, description: str | None = None) -> Any:
    """An asset check that runs a contract. batch_id / where / window may be callables of the check context,
    e.g. lambda ctx: ctx.partition_key."""
    check_name = name or f"odcr_{(contract_id or 'contract').replace('-', '_')}"

    @dg.asset_check(asset=asset, name=check_name, blocking=blocking,
                    description=description or f"odcr data contract {contract_id or contract_path}")
    def _check(context):  # noqa: ANN001 - Dagster inspects this annotation
        result = contract_gate(config_path, contract_id=contract_id, contract_path=contract_path,
                               connection=connection, batch_id=_value(batch_id, context), where=_value(where, context),
                               window=_value(window, context), grace=grace, mode=mode, objects=objects)
        stops = result.blocks(fail_on_warn)
        meta = {**{k: v for k, v in metadata(result).items() if v is not None},
                "report": dg.MetadataValue.md(markdown(result))}
        severity = dg.AssetCheckSeverity.ERROR if stops else dg.AssetCheckSeverity.WARN
        return dg.AssetCheckResult(passed=result.status == "pass", severity=severity, metadata=meta,
                                   description=result.summary().splitlines()[0])

    return _check


def odcr_contract_op(*, config_path: str, contract_id: str | None = None, contract_path: str | None = None,
                     connection: str = "main", name: str | None = None, fail_on_warn: bool = False,
                     **gate: Any) -> Any:
    """An op for op-based jobs. Config at launch: batch_id, where, window (strings)."""

    @dg.op(name=name or f"odcr_{(contract_id or 'contract').replace('-', '_')}",
           config_schema={"batch_id": dg.Field(str, is_required=False), "where": dg.Field(str, is_required=False),
                          "window": dg.Field(str, is_required=False)})
    def _op(context):  # noqa: ANN001 - Dagster inspects this annotation
        cfg = context.op_config or {}
        result = contract_gate(config_path, contract_id=contract_id, contract_path=contract_path,
                               connection=connection, batch_id=cfg.get("batch_id"), where=cfg.get("where"),
                               window=cfg.get("window"), **gate)
        context.add_output_metadata({"report": dg.MetadataValue.md(markdown(result))})
        if result.blocks(fail_on_warn):
            raise dg.Failure(description=result.summary(), metadata=metadata(result))
        return result.to_dict()

    return _op


def odcr_reconcile_op(*, config_path: str, spec_path: str, connection: str = "main", name: str | None = None) -> Any:
    """An op that reconciles source and target; config at launch: batch_id."""

    @dg.op(name=name or "odcr_reconcile", config_schema={"batch_id": dg.Field(str, is_required=False)})
    def _op(context):  # noqa: ANN001 - Dagster inspects this annotation
        result = reconcile_gate(config_path, spec_path=spec_path, batch_id=(context.op_config or {}).get("batch_id"),
                                connection=connection)
        try:
            check(result)
        except RuntimeError as exc:
            raise dg.Failure(description=str(exc)) from exc
        return {"run_id": result.run_id, "status": result.status}

    return _op
