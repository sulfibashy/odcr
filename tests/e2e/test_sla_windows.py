"""Freshness / retention (slaProperties), event-time windows with a grace period, volume against history and
`odcr generate`, on every reachable adapter."""

from __future__ import annotations

import uuid

import pytest

from odcr import samples
from odcr.contract import parse_contract
from odcr.generate import generate_contract
from odcr.runner import run_contract
from tests.conftest import contract_doc, drop, load, object_name, where

pytestmark = pytest.mark.e2e


def _results(result):
    return {r.check_id: r for r in result.objects[0].results}


def test_freshness_and_retention(db, config):
    name = object_name(db)
    phys = load(db, name, samples.GOOD)
    try:
        doc = contract_doc(db, phys)
        doc["slaDefaultElement"] = "orders.order_date"
        doc["slaProperties"] = [{"property": "latency", "value": 1, "unit": "d"},
                                {"property": "retention", "value": 100, "unit": "y"},
                                {"property": "frequency", "value": 1, "unit": "d"}]  # documentation only
        result = run_contract(parse_contract(doc), db, config, send_notifications=False)
        by_id = _results(result)
        assert by_id["orders.order_date.latency"].status == "failed", result.summary()
        assert by_id["orders.order_date.latency"].actual.endswith(" d")
        assert by_id["orders.order_date.retention"].status == "passed", result.summary()
        assert result.status == "fail"

        doc["slaProperties"] = [{"property": "latency", "value": 1, "valueExt": 100000, "unit": "d"}]
        result = run_contract(parse_contract(doc), db, config, send_notifications=False)
        assert _results(result)["orders.order_date.latency"].status == "warning", result.summary()
        assert result.status == "warn"
        assert run_contract(parse_contract(doc), db, config, send_notifications=False, sla=False).status == "pass"
    finally:
        drop(db, name)


def test_event_time_windows_and_grace(db, config):
    name = object_name(db)
    phys = load(db, name, samples.ROWS)
    try:
        contract = parse_contract(contract_doc(db, phys))
        day1 = run_contract(contract, db, config, window="order_date:2026-11-01", send_notifications=False)
        assert day1.objects[0].rows_checked == 2 and day1.status == "pass", day1.summary()
        assert day1.batch_id.startswith("order_date:2026-11-01")

        two_days = run_contract(contract, db, config, window="order_date:2026-11-01/2d", send_notifications=False)
        assert two_days.objects[0].rows_checked == 4 and two_days.status == "pass", two_days.summary()

        bad_day = run_contract(contract, db, config, window="order_date:2026-11-03", send_notifications=False)
        assert bad_day.objects[0].rows_checked == 4 and bad_day.status == "fail"

        # an empty window that closed long ago: incomplete
        empty = run_contract(contract, db, config, window="order_date:2026-11-10", grace="2h",
                             send_notifications=False)
        assert _results(empty)["orders.rowCount"].status == "failed", empty.summary()

        # an empty window that is still open: late data can still arrive, so only a warning
        open_ = run_contract(contract, db, config, window="order_date:2099-01-01", grace="2h",
                             send_notifications=False)
        rc = _results(open_)["orders.rowCount"]
        assert rc.status == "warning" and "window open until" in rc.message, open_.summary()
        assert open_.status == "warn"
    finally:
        drop(db, name)


def test_volume_against_previous_runs(db, config):
    name = object_name(db)
    phys = load(db, name, samples.ROWS)
    try:
        doc = contract_doc(db, phys)
        doc["id"] = f"volume_{uuid.uuid4().hex[:8]}"
        doc["schema"][0]["quality"].append({"name": "orders.volume", "metric": "rowCount",
                                            "arguments": {"comparedTo": "previousRuns", "minRuns": 2},
                                            "mustBeBetween": [50, 200]})
        contract = parse_contract(doc)

        def volume(batch: str):
            res = run_contract(contract, db, config, batch_id=batch, where=where(db, batch), send_notifications=False)
            return _results(res)["orders.volume"]

        assert volume("batch-001").status == "skipped"  # no history yet
        assert volume("batch-001").status == "skipped"  # one good run
        assert volume("batch-001").status == "passed"   # 4 rows vs an average of 4
        missing = volume("batch-404")                    # nothing loaded: 0% of the usual volume
        assert missing.status == "failed" and missing.actual == "0%", missing
    finally:
        drop(db, name)


def test_null_rate_against_previous_runs(db, config):
    """A batch that is valid but still wrong: its NULL share jumps compared with earlier batches."""
    name = object_name(db)
    phys = load(db, name, samples.ROWS)
    try:
        doc = contract_doc(db, phys)
        doc["id"] = f"trend_{uuid.uuid4().hex[:8]}"
        prop = next(p for p in doc["schema"][0]["properties"] if p["name"] == "customer_id")
        prop.pop("required", None)  # only the trend rule judges NULLs here
        prop["quality"] = [r for r in prop.get("quality", []) if r.get("metric") != "nullValues"] + [
            {"name": "orders.customer_null_trend", "metric": "nullValues", "unit": "percent",
             "arguments": {"comparedTo": "previousRuns", "minRuns": 2}, "mustBeLessOrEqualTo": 5}]
        contract = parse_contract(doc)

        def trend(batch: str):
            res = run_contract(contract, db, config, batch_id=batch, where=where(db, batch), send_notifications=False)
            return _results(res)["orders.customer_null_trend"]

        first = trend("batch-001")
        assert first.status == "skipped" and first.actual == "0%", first  # value kept for later runs
        assert trend("batch-001").status == "skipped"   # one good run so far
        assert trend("batch-001").status == "passed"    # 0% vs an average of 0%
        jump = trend("batch-002")                         # 1 of 4 customers NULL: +25 points
        assert jump.status == "failed" and jump.actual == "25%", jump
        assert "+25 points" in jump.message, jump
    finally:
        drop(db, name)


def test_shared_data_stays_within_its_classification(db, config):
    """An export or data product for an audience: no column above the ceiling, no unclassified extra columns."""
    name = object_name(db)
    phys = load(db, name, samples.GOOD)
    try:
        doc = contract_doc(db, phys)
        doc["id"] = f"share_{uuid.uuid4().hex[:8]}"
        doc["schema"][0]["quality"] = []
        for prop in doc["schema"][0]["properties"]:
            prop.pop("quality", None)
            prop["classification"] = "confidential" if prop["name"] == "customer_id" else "internal"
        contract = parse_contract(doc)

        def run(ceiling):
            res = run_contract(contract, db, config, where=where(db, "batch-001"), send_notifications=False,
                               max_classification=ceiling, sla=False)
            return res, _results(res)

        res, results = run("internal")
        assert results["orders.customer_id.classification"].status == "failed", results
        assert results["orders.order_id.classification"].status == "passed"
        assert res.status == "fail"
        res, results = run("confidential")
        assert results["orders.customer_id.classification"].status == "passed"
        assert res.status in ("pass", "warn"), res.summary()

        doc["schema"][0]["properties"] = [p for p in doc["schema"][0]["properties"] if p["name"] != "status"]
        res = run_contract(parse_contract(doc), db, config, where=where(db, "batch-001"), send_notifications=False,
                           max_classification="confidential", sla=False)
        extra = _results(res)["orders.no_extra_columns"]
        if db.dialect not in ("mongodb", "cosmosdb"):  # documents: fields outside the contract are not listed
            assert extra.status == "failed" and "status" in str(extra.actual), extra
    finally:
        drop(db, name)


def test_generate_a_contract_from_live_data(db, config):
    name = object_name(db)
    phys = load(db, name, samples.GOOD)
    try:
        doc = generate_contract(db, phys, contract_id=f"gen_{uuid.uuid4().hex[:6]}")
        props = {p["name"]: p for p in doc["schema"][0]["properties"]}
        assert {"order_id", "customer_id", "status", "amount", "order_date", "load_id"} <= set(props), props
        assert props["order_id"].get("required") and props["order_id"].get("unique"), props["order_id"]
        if db.dialect not in ("files", "mongodb", "kafka", "sqlite"):  # catalogs with exact types
            assert props["order_id"]["logicalType"] == "integer"
            assert props["order_date"]["logicalType"] == "date"
        result = run_contract(parse_contract(doc), db, config, send_notifications=False)
        assert result.status in ("pass", "warn"), result.summary()
        assert not result.objects[0].failed, result.summary()
    finally:
        drop(db, name)


def test_observe_mode_and_schema_severities(db, config):
    name = object_name(db)
    phys = load(db, name, samples.ROWS)
    try:
        doc = contract_doc(db, phys)
        contract = parse_contract(doc)
        enforced = run_contract(contract, db, config, send_notifications=False)
        assert enforced.status == "fail" and enforced.blocks()

        observed = run_contract(contract, db, config, send_notifications=False, mode="observe")
        assert observed.status == "warn" and not observed.blocks(fail_on_warn=True), observed.summary()
        assert not observed.objects[0].failed
        assert any("would stop the pipeline" in r.message for r in observed.objects[0].warned)
        assert "observe mode" in observed.summary()

        doc["status"] = "draft"  # a new contract being rolled out: observe by default
        assert run_contract(parse_contract(doc), db, config, send_notifications=False).mode == "observe"

        # a column the contract expects is renamed away: missing_columns at warning severity only warns
        doc["status"] = "active"
        doc["schema"][0]["properties"].append({"name": "promo_code", "logicalType": "string"})
        doc["customProperties"] = [{"property": "odcr.missingColumns", "value": "warning"}]
        res = _results(run_contract(parse_contract(doc), db, config, send_notifications=False))
        assert res["orders.promo_code.exists"].status == "warning"
        doc["customProperties"] = [{"property": "odcr.missingColumns", "value": "ignore"}]
        res = _results(run_contract(parse_contract(doc), db, config, send_notifications=False))
        assert "orders.promo_code.exists" not in res
    finally:
        drop(db, name)
