"""Dagster, Prefect and Luigi integrations, on a scaffolded SQLite project (skipped where not installed)."""

from __future__ import annotations

from pathlib import Path

import pytest

from odcr.cli import main
from odcr.integrations.core import ContractBroken, check, contract_gate, markdown, metadata, reconcile_gate


@pytest.fixture
def project(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "p"
    main(["init", str(root), "--adapter", "sqlite", "--no-input", "--alerts", "none"])
    monkeypatch.setenv("SQLITE_PATH", str(root / "db.sqlite"))
    monkeypatch.delenv("ODCR_ENV", raising=False)
    main(["seed", "-c", str(root / "odcr.yaml")])
    return root / "odcr.yaml"


GOOD = {"contract_id": "orders", "batch_id": "batch-001", "where": "load_id = 'batch-001'"}
BAD = {"contract_id": "orders", "batch_id": "batch-002", "where": "load_id = 'batch-002'"}


def test_core_gate(project):
    ok = contract_gate(project, **GOOD, send_notifications=False)
    assert ok.status == "pass" and check(ok) is ok
    assert metadata(ok)["rows_checked"] == 4 and markdown(ok).startswith("**Contract orders")
    bad = contract_gate(project, **BAD, send_notifications=False)
    with pytest.raises(ContractBroken) as exc:
        check(bad)
    assert exc.value.result is bad and "FAIL" in str(exc.value)
    observed = contract_gate(project, **BAD, mode="observe", send_notifications=False)
    assert check(observed, fail_on_warn=True) is observed  # observe never stops
    recon = reconcile_gate(project, spec_path=str(project.parent / "reconciliations/orders.recon.yaml"),
                           batch_id="batch-001", send_notifications=False)
    assert recon.status in ("pass", "fail")


def test_dagster_asset_check(project):
    dg = pytest.importorskip("dagster")
    from odcr.integrations.dagster import odcr_asset_check, odcr_contract_op

    @dg.asset
    def orders() -> None:
        return None

    good = odcr_asset_check(orders, config_path=str(project), name="good", **GOOD)
    bad = odcr_asset_check(orders, config_path=str(project), name="bad", **BAD)
    observed = odcr_asset_check(orders, config_path=str(project), name="observed", mode="observe", **BAD)
    res = dg.materialize([orders, good, bad, observed], raise_on_error=False)
    evals = {e.check_name: e for e in res.get_asset_check_evaluations()}
    assert evals["good"].passed
    assert not evals["bad"].passed and evals["bad"].severity == dg.AssetCheckSeverity.ERROR
    assert not evals["observed"].passed and evals["observed"].severity == dg.AssetCheckSeverity.WARN
    assert evals["bad"].metadata["checks_failed"].value > 0 and "report" in evals["bad"].metadata

    op = odcr_contract_op(config_path=str(project), contract_id="orders")
    job = dg.GraphDefinition(name="g", node_defs=[op]).to_job()
    ok = job.execute_in_process(run_config={"ops": {"odcr_orders": {"config": {"where": GOOD["where"]}}}})
    assert ok.success
    failed = job.execute_in_process(run_config={"ops": {"odcr_orders": {"config": {"where": BAD["where"]}}}},
                                    raise_on_error=False)
    assert not failed.success


def test_prefect_tasks(project, tmp_path, monkeypatch):
    pytest.importorskip("prefect")
    monkeypatch.setenv("PREFECT_HOME", str(tmp_path / "prefect"))
    from prefect import flow
    from prefect.testing.utilities import prefect_test_harness

    from odcr.integrations.prefect import odcr_contract_gate

    @flow
    def good():
        return odcr_contract_gate(str(project), **GOOD)

    @flow
    def bad():
        return odcr_contract_gate(str(project), **BAD)

    with prefect_test_harness():
        assert good()["status"] == "pass"
        state = bad(return_state=True)
        assert state.is_failed()


def test_luigi_task(project, tmp_path):
    luigi = pytest.importorskip("luigi")
    from odcr.integrations.luigi import OdcrContractTask

    marker = tmp_path / "markers"
    ok = OdcrContractTask(config_path=str(project), marker_dir=str(marker), **GOOD)
    assert luigi.build([ok], local_scheduler=True, log_level="ERROR")
    assert ok.complete() and Path(ok.output().path).exists()
    bad = OdcrContractTask(config_path=str(project), marker_dir=str(marker), **BAD)
    assert not luigi.build([bad], local_scheduler=True, log_level="ERROR")
    assert not bad.complete()
