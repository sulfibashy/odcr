"""Unit tests: slaProperties parsing, durations, windows, timestamps, generate helpers."""

from __future__ import annotations

import datetime as dt

import pytest

from odcr.adapters import adapter_class
from odcr.contract import ContractError, duration_seconds, parse_contract
from odcr.generate import logical_type, to_yaml
from odcr.runner import as_utc, parse_window


def _doc(**extra):
    doc = {"apiVersion": "v3.0.2", "kind": "DataContract", "id": "orders", "version": "1",
           "schema": [{"name": "orders", "physicalName": "sales.orders",
                       "properties": [{"name": "id"}, {"name": "loaded_at"}]}]}
    doc.update(extra)
    return doc


def test_sla_properties_are_parsed():
    c = parse_contract(_doc(slaDefaultElement="orders.loaded_at", slaProperties=[
        {"property": "latency", "value": 2, "valueExt": 6, "unit": "h"},
        {"property": "retention", "value": 7, "unit": "y", "element": "sales.orders.id"},
        {"property": "frequency", "value": 1, "unit": "d"},
        {"property": "timeOfAvailability", "value": "09:00"}]))
    assert [(s.property, s.check, s.column) for s in c.sla] == [
        ("latency", "freshness", "loaded_at"), ("retention", "retention", "id")]
    assert c.sla[0].seconds == 7200 and c.sla[0].ext_seconds == 21600


def test_single_object_element_can_be_just_the_column():
    c = parse_contract(_doc(slaProperties=[{"property": "freshness", "value": 30, "unit": "min",
                                            "element": "loaded_at"}]))
    assert c.sla[0].object_name == "orders" and c.sla[0].seconds == 1800


@pytest.mark.parametrize("sla, problem", [
    ({"property": "latency", "value": 2, "unit": "h"}, "needs element"),
    ({"property": "latency", "value": "soon", "unit": "h", "element": "orders.loaded_at"}, "numeric value"),
    ({"property": "latency", "value": 2, "unit": "fortnights", "element": "orders.loaded_at"}, "unknown unit"),
    ({"property": "latency", "value": 6, "valueExt": 2, "unit": "h", "element": "orders.loaded_at"}, "valueExt"),
    ({"property": "latency", "value": 2, "unit": "h", "element": "other.loaded_at"}, "needs element"),
])
def test_invalid_sla_properties(sla, problem):
    with pytest.raises(ContractError) as exc:
        parse_contract(_doc(slaProperties=[sla]))
    assert any(problem in p for p in exc.value.problems), exc.value.problems


def test_compared_to_previous_runs_only():
    doc = _doc()
    doc["schema"][0]["quality"] = [{"metric": "nullValues", "arguments": {"comparedTo": "lastYear"},
                                    "mustBeLessOrEqualTo": 5}]
    with pytest.raises(ContractError):
        parse_contract(doc)


def test_metrics_can_be_compared_with_previous_runs():
    doc = _doc()
    doc["schema"][0]["quality"] = [{"metric": m, "unit": "percent", "arguments": {"comparedTo": "previousRuns"},
                                    "mustBeLessOrEqualTo": 5}
                                   for m in ("nullValues", "missingValues", "duplicateValues")]
    assert len(parse_contract(doc).schema[0].quality) == 3


@pytest.mark.parametrize("text, seconds", [("2h", 7200), ("30 min", 1800), ("1.5d", 129600), (45, 45),
                                           ("1w", 604800), ("90s", 90)])
def test_durations(text, seconds):
    assert duration_seconds(text) == seconds


def test_bad_duration():
    with pytest.raises(ValueError):
        duration_seconds("soon")


def test_windows():
    assert parse_window("order_date:2026-11-27") == ("order_date", dt.datetime(2026, 11, 27), dt.datetime(2026, 11, 28))
    col, start, end = parse_window("event_ts:2026-11-27T10:00/1h")
    assert (col, start, end) == ("event_ts", dt.datetime(2026, 11, 27, 10), dt.datetime(2026, 11, 27, 11))
    with pytest.raises(ValueError):
        parse_window("2026-11-27")
    with pytest.raises(ValueError):
        parse_window("order_date:yesterday")


def test_timestamps_from_any_driver():
    utc = dt.timezone.utc
    assert as_utc(dt.datetime(2026, 1, 1, 12)) == dt.datetime(2026, 1, 1, 12, tzinfo=utc)
    assert as_utc("2026-01-01T12:00:00Z") == dt.datetime(2026, 1, 1, 12, tzinfo=utc)
    assert as_utc(dt.date(2026, 1, 1)) == dt.datetime(2026, 1, 2, tzinfo=utc)  # end of that day
    from zoneinfo import ZoneInfo
    assert as_utc(dt.datetime(2026, 7, 1, 12), ZoneInfo("Europe/Stockholm")).hour == 10
    assert as_utc("not a date") is None and as_utc(None) is None


@pytest.mark.parametrize("dialect, start", [
    ("postgres", "TIMESTAMP '2026-11-27 10:00:00.000000'"),
    ("sqlserver", "CAST('2026-11-27 10:00:00.000000' AS DATETIME2)"),
    ("sqlite", "'2026-11-27 10:00:00'"),
    ("clickhouse", "toDateTime64('2026-11-27 10:00:00.000000', 6)"),
])
def test_window_literals(dialect, start, monkeypatch):
    a = adapter_class(dialect)()
    monkeypatch.setattr(a, "columns", lambda name: {"ts": "timestamp"})
    cond = a.window_condition("t", "ts", dt.datetime(2026, 11, 27, 10), dt.datetime(2026, 11, 27, 11))
    assert start in cond


def test_window_on_a_date_column_uses_dates(monkeypatch):
    a = adapter_class("sqlserver")()
    monkeypatch.setattr(a, "columns", lambda name: {"d": "date"})
    assert "AS DATE" in a.window_condition("t", "d", dt.datetime(2026, 11, 27), dt.datetime(2026, 11, 28))
    assert a.combine_where("a = 1", None, "b = 2") == "(a = 1) AND (b = 2)"
    assert a.combine_where(None, "b = 2") == "b = 2"


@pytest.mark.parametrize("data_type, expected", [
    ("bigint", "integer"), ("decimal(12,2)", "number"), ("varchar(50)", "string"), ("date", "date"),
    ("timestamp with time zone", "timestamp"), ("datetime2", "timestamp"), ("boolean", "boolean"),
    ("tinyint", "integer"), ("Nullable(String)", "string"), ("", None), ("geography", None),
])
def test_logical_types(data_type, expected):
    assert logical_type(data_type) == expected


def test_generated_yaml_has_review_header_and_sla_hint():
    text = to_yaml({"id": "orders", "slaDefaultElement": "orders.loaded_at", "schema": []}, "sales.orders", 42)
    assert text.startswith("# Generated by `odcr generate` from sales.orders (42 rows profiled)")
    assert "# slaProperties:" in text
