# Contracts from existing data

Writing the first contract by hand is the slowest step. `odcr generate` writes it for you from a table, view,
collection, file or topic that already exists:

```bash
odcr generate sales.orders -C main                    # writes contracts/orders.odcs.yaml
odcr generate sales.orders -C main --stdout           # or print it
odcr generate "abfss://landing@lake.dfs.core.windows.net/orders/*.parquet" -C lake --id orders_files
odcr generate orders -C main --where "load_id = '42'" # profile one recent batch only
```

What it fills in:

| From | Becomes |
| --- | --- |
| the catalog's column types | `logicalType` and `physicalType` |
| no NULLs in the data | `required: true` |
| every value different | `unique: true` |
| a few distinct text values (status codes, countries) | an `invalidValues` rule with those values |
| a non-empty object | `rowCount > 0` |
| a date / timestamp column | `slaDefaultElement`, and a commented freshness example |

Then **review it**: keep what consumers rely on, remove what only happens to be true today, add owners, support
channels and SLAs, set `status: active`, and run it:

```bash
odcr lint
odcr run --contract-id orders -C main
```

Options: `--id`, `--name`, `--domain`, `--owner`, `--output FILE`, `--force` (overwrite), `--no-profile`
(schema only, without reading data), `--max-values` (largest value list to suggest, default 10).

From Python:

```python
from odcr import generate_contract
from odcr.generate import to_yaml

doc = generate_contract(db, "sales.orders", owner="order-team")
print(to_yaml(doc, "sales.orders"))
```
