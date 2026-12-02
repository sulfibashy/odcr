"""odcr diff: which contract changes break consumers, and whether the version says so."""

from __future__ import annotations

import copy
import subprocess
import sys
from pathlib import Path

import yaml

from odcr.diff import BREAKING, MINOR, diff_contracts

BASE = {
    "apiVersion": "v3.2.0", "kind": "DataContract", "id": "orders", "version": "1.2.0", "status": "active",
    "schema": [{"name": "orders", "physicalName": "dbo.orders", "properties": [
        {"name": "order_id", "logicalType": "integer", "required": True, "unique": True},
        {"name": "customer_id", "logicalType": "integer", "classification": "internal"},
        {"name": "status", "logicalType": "string", "quality": [
            {"name": "status_valid", "metric": "invalidValues",
             "arguments": {"validValues": ["NEW", "PAID"]}}]},
    ]}],
    "slaDefaultElement": "orders.order_date",
    "slaProperties": [{"property": "latency", "value": 2, "valueExt": 6, "unit": "h"}],
}


def _new(**version):
    doc = copy.deepcopy(BASE)
    doc["version"] = version.get("v", "1.2.0")
    return doc


def _levels(result):
    return {(c.where, c.level) for c in result.changes}


def test_no_changes():
    result = diff_contracts(BASE, copy.deepcopy(BASE))
    assert result.changes == [] and result.ok


def test_removed_column_and_weaker_guarantees_are_breaking():
    new = _new(v="1.3.0")
    props = new["schema"][0]["properties"]
    props[0]["unique"] = False
    del props[1]
    props[1]["logicalType"] = "integer"
    new["slaProperties"][0]["valueExt"] = 12
    result = diff_contracts(BASE, new)
    assert ("orders.customer_id", BREAKING) in _levels(result)
    assert ("orders.order_id", BREAKING) in _levels(result)
    assert ("orders.status", BREAKING) in _levels(result)
    assert ("slaProperties", BREAKING) in _levels(result)
    assert not result.ok and "major version" in result.problems[0]
    new["version"] = "2.0.0"
    assert diff_contracts(BASE, new).ok


def test_new_allowed_values_and_stricter_classification_break_consumers():
    new = _new(v="1.3.0")
    new["schema"][0]["properties"][2]["quality"][0]["arguments"]["validValues"].append("REFUNDED")
    new["schema"][0]["properties"][1]["classification"] = "restricted"
    result = diff_contracts(BASE, new)
    assert any("allows new values" in c.message for c in result.breaking)
    assert any("classification internal -> restricted" in c.message for c in result.breaking)
    assert not result.ok


def test_additions_are_minor_and_need_a_version_bump():
    new = _new()
    new["schema"][0]["properties"].append({"name": "channel", "logicalType": "string"})
    new["schema"][0]["properties"][1]["required"] = True
    result = diff_contracts(BASE, new)
    assert {c.level for c in result.changes} == {MINOR}
    assert not result.ok and "new version" in result.problems[0]
    new["version"] = "1.3.0"
    assert diff_contracts(BASE, new).ok


def test_cli_against_a_git_ref(tmp_path: Path):
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    f = tmp_path / "contracts" / "orders.odcs.yaml"
    f.parent.mkdir()
    f.write_text(yaml.safe_dump(BASE))
    git("add", ".")
    git("commit", "-qm", "v1")
    changed = _new(v="1.3.0")
    del changed["schema"][0]["properties"][1]
    f.write_text(yaml.safe_dump(changed))
    run = subprocess.run([sys.executable, "-m", "odcr", "diff", str(tmp_path / "contracts"), "--base", "HEAD"],
                         capture_output=True, text=True, cwd=tmp_path)
    assert run.returncode == 1, run.stdout + run.stderr
    assert "column removed" in run.stdout and "major version" in run.stdout
    changed["version"] = "2.0.0"
    f.write_text(yaml.safe_dump(changed))
    run = subprocess.run([sys.executable, "-m", "odcr", "diff", str(tmp_path / "contracts"), "--base", "HEAD"],
                         capture_output=True, text=True, cwd=tmp_path)
    assert run.returncode == 0, run.stdout + run.stderr
