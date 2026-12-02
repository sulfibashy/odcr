"""The reference projects in examples/ must match what `odcr init` generates today."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_examples_are_up_to_date(tmp_path):
    spec = importlib.util.spec_from_file_location("gen", ROOT / "scripts" / "generate_examples.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    gen.generate(tmp_path)
    expected = {p.relative_to(tmp_path): p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file()}
    actual = {p.relative_to(ROOT / "examples"): p.read_text(encoding="utf-8")
              for p in (ROOT / "examples").rglob("*") if p.is_file()}
    assert sorted(actual) == sorted(expected), "run: python scripts/generate_examples.py"
    stale = [str(k) for k in expected if actual[k] != expected[k]]
    assert not stale, f"out of date (run python scripts/generate_examples.py): {stale[:5]}"


def test_adapter_docs_are_up_to_date(tmp_path):
    spec = importlib.util.spec_from_file_location("gendocs", ROOT / "scripts" / "generate_docs.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    gen.generate(tmp_path)
    for page in (tmp_path / "adapters").glob("*.md"):
        current = (ROOT / "docs" / "adapters" / page.name).read_text(encoding="utf-8")
        assert current == page.read_text(encoding="utf-8"), f"run: python scripts/generate_docs.py ({page.name})"


def test_connector_packages_are_up_to_date(tmp_path):
    spec = importlib.util.spec_from_file_location("conn", ROOT / "scripts" / "build_connectors.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    gen.generate(out=tmp_path)
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == sorted(p.name for p in (ROOT / "connectors").iterdir()), "run: python scripts/build_connectors.py"
    for name in names:
        for f in ("pyproject.toml", "README.md"):
            assert (tmp_path / name / f).read_text() == (ROOT / "connectors" / name / f).read_text(), \
                f"connectors/{name}/{f} is stale: run python scripts/build_connectors.py"
    assert "odcr-postgres" in names and "odcr-all" in names and "odcr-synapse" in names


def test_docker_entrypoint_knows_every_command():
    import argparse

    from odcr.cli import build_parser

    script = (ROOT / "docker-entrypoint.sh").read_text()
    sub = next(a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction))
    for name in sub.choices:
        assert f"|{name}|" in script or f"|{name})" in script, f"docker-entrypoint.sh does not route '{name}'"


@pytest.mark.parametrize("version", ["3.1.0", "3.2.0"])
def test_contracts_odcr_writes_are_valid_odcs(version):
    """Scaffolded and generated contracts, with SLAs, odcr customProperties, volume and trend rules, validate against
    the official ODCS JSON schemas (tests/fixtures, from bitol-io/open-data-contract-standard, Apache-2.0)."""
    import json

    import yaml

    jsonschema = pytest.importorskip("jsonschema")
    from odcr import samples
    from odcr.adapters import get_adapter
    from odcr.generate import generate_contract

    schema = json.loads((ROOT / "tests" / "fixtures" / f"odcs-json-schema-v{version}.json").read_text())
    validator = jsonschema.validators.validator_for(schema)(schema)
    doc = yaml.safe_load((ROOT / "examples" / "duckdb" / "contracts" / "sales" / "orders.odcs.yaml").read_text())
    doc["slaDefaultElement"] = "orders.order_date"
    doc["slaProperties"] = [{"property": "latency", "value": 2, "valueExt": 6, "unit": "h"}]
    doc["customProperties"] = [{"property": "odcr.mode", "value": "observe"},
                               {"property": "odcr.extraColumns", "value": "error"}]
    doc["schema"][0]["quality"].append({"name": "orders.volume", "metric": "rowCount", "mustBeBetween": [50, 200],
                                        "arguments": {"comparedTo": "previousRuns", "minRuns": 2}})
    doc["schema"][0]["properties"][1].setdefault("quality", []).append(
        {"name": "orders.customer_null_trend", "metric": "nullValues", "unit": "percent", "mustBeLessOrEqualTo": 5,
         "arguments": {"comparedTo": "previousRuns"}})
    with get_adapter({"type": "duckdb"}) as db:
        db.create_sample("orders", samples.COLUMNS, samples.ROWS)
        generated = generate_contract(db, "orders", owner="order-team")
    for name, contract in (("scaffolded", doc), ("generated", generated)):
        contract = {**contract, "apiVersion": f"v{version}"}
        errors = [f"{list(e.path)}: {e.message}" for e in validator.iter_errors(contract)]
        assert not errors, f"{name} contract is not valid ODCS {version}: {errors}"


def test_odcr_writes_odcs_3_2():
    from odcr import samples
    from odcr.adapters import get_adapter
    from odcr.generate import generate_contract

    with get_adapter({"type": "duckdb"}) as db:
        db.create_sample("orders", samples.COLUMNS, samples.ROWS)
        assert generate_contract(db, "orders")["apiVersion"] == "v3.2.0"
    example = (ROOT / "examples" / "duckdb" / "contracts" / "sales" / "orders.odcs.yaml").read_text()
    assert "apiVersion: v3.2.0" in example
