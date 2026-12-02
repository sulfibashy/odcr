"""Unit tests: enforce / observe modes, schema check severities and environment policies."""

from __future__ import annotations

import pytest

from odcr.config import ConfigError, parse_config
from odcr.contract import ContractError, parse_contract
from odcr.policy import resolve
from odcr.runner import RunResult


def _contract(status="active", **custom):
    props = [{"property": k, "value": v} for k, v in custom.items()]
    doc = {"apiVersion": "v3.0.2", "kind": "DataContract", "id": "orders", "version": "1", "status": status,
           "schema": [{"name": "orders", "properties": [{"name": "id"}]}]}
    if props:
        doc["customProperties"] = props
    return parse_contract(doc)


CONFIG = {"connections": {"main": {"type": "duckdb"}}, "environment": "dev",
          "policies": {"dev": {"mode": "observe"}, "prod": {"mode": "enforce", "fail_on_warn": True,
                                                              "schema_checks": {"extra_columns": "error"}}},
          "schema_checks": {"type_mismatch": "warning"}}


def test_defaults():
    p = resolve(_contract(), parse_config({"connections": {}}))
    assert (p.mode, p.fail_on_warn, p.reason) == ("enforce", False, "default")
    assert p.schema == {"missing_columns": "error", "type_mismatch": "error", "extra_columns": "warning"}


def test_environment_policy():
    dev = resolve(_contract(), parse_config(CONFIG))
    assert dev.mode == "observe" and dev.reason == "environment dev"
    assert dev.schema["type_mismatch"] == "warning"
    prod = resolve(_contract(), parse_config({**CONFIG, "environment": "prod"}))
    assert prod.mode == "enforce" and prod.fail_on_warn
    assert prod.schema["extra_columns"] == "error" and prod.schema["type_mismatch"] == "warning"


def test_priority_cli_then_contract_then_status_then_environment():
    prod = parse_config({**CONFIG, "environment": "prod"})
    assert resolve(_contract(status="draft"), prod).mode == "observe"           # rolling out a new contract
    assert resolve(_contract(status="proposed"), prod).reason == "contract status proposed"
    assert resolve(_contract(status="draft", **{"odcr.mode": "enforce"}), prod).mode == "enforce"
    assert resolve(_contract(**{"odcr.mode": "observe"}), prod).reason == "contract (odcr.mode)"
    assert resolve(_contract(**{"odcr.mode": "observe"}), prod, mode="enforce").mode == "enforce"


def test_contract_schema_severities_win():
    p = resolve(_contract(**{"odcr.extraColumns": "ignore", "odcr.missingColumns": "warning"}),
                parse_config({**CONFIG, "environment": "prod"}))
    assert p.schema == {"missing_columns": "warning", "type_mismatch": "warning", "extra_columns": "ignore"}


@pytest.mark.parametrize("custom", [{"odcr.mode": "sometimes"}, {"odcr.extraColumns": "panic"},
                                    {"odcr.unknown": "x"}])
def test_invalid_contract_settings(custom):
    with pytest.raises(ContractError):
        _contract(**custom)


def test_other_custom_properties_are_kept_and_ignored():
    assert _contract(**{"businessOwner": "sales"}).raw["customProperties"][0]["value"] == "sales"


@pytest.mark.parametrize("doc", [
    {"policies": {"dev": {"mode": "loud"}}},
    {"policies": {"dev": {"colour": "red"}}},
    {"schema_checks": {"extra_columns": "maybe"}},
    {"schema_checks": {"new_tables": "error"}},
    {"environment": "staging", "policies": {"dev": {"mode": "observe"}}},
])
def test_invalid_config(doc):
    with pytest.raises(ConfigError):
        parse_config({"connections": {}, **doc})


@pytest.mark.parametrize("status, mode, fail_on_warn, cli, blocks", [
    ("fail", "enforce", False, False, True),
    ("warn", "enforce", False, False, False),
    ("warn", "enforce", True, False, True),    # policy
    ("warn", "enforce", False, True, True),    # --fail-on-warn
    ("fail", "observe", True, True, False),    # observe never blocks
    ("pass", "enforce", True, True, False),
])
def test_blocks(status, mode, fail_on_warn, cli, blocks):
    r = RunResult("c", "1", None, status, mode=mode, fail_on_warn=fail_on_warn)
    assert r.blocks(cli) is blocks


def test_max_classification_from_contract_and_command_line():
    from odcr.config import parse_config
    from odcr.contract import parse_contract
    from odcr.policy import PolicyError, resolve

    doc = {"apiVersion": "v3.2.0", "kind": "DataContract", "id": "share", "version": "1.0.0",
           "customProperties": [{"property": "odcr.maxClassification", "value": "internal"}],
           "schema": [{"name": "t", "properties": [{"name": "a", "classification": "public"}]}]}
    contract = parse_contract(doc)
    cfg = parse_config({"connections": {"main": {"type": "duckdb"}}})
    assert resolve(contract, cfg).max_classification == "internal"
    assert resolve(contract, cfg, max_classification="public").max_classification == "public"
    with pytest.raises(PolicyError):
        resolve(contract, cfg, max_classification="secret")
    custom = parse_config({"connections": {"main": {"type": "duckdb"}},
                           "classification_levels": ["open", "internal", "confidential", "strictly confidential"]})
    assert resolve(contract, custom).classification_levels[0] == "open"


def test_contract_for_shared_data_cannot_list_restricted_columns():
    from odcr.contract import ContractError, parse_contract

    doc = {"apiVersion": "v3.2.0", "kind": "DataContract", "id": "share", "version": "1.0.0",
           "customProperties": [{"property": "odcr.maxClassification", "value": "internal"}],
           "schema": [{"name": "t", "properties": [{"name": "ssn", "classification": "restricted"}]}]}
    with pytest.raises(ContractError) as err:
        parse_contract(doc)
    assert "above odcr.maxClassification" in str(err.value.problems)
