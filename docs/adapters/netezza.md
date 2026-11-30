# IBM Netezza

IBM Netezza / NPS (nzpy driver); TLS with security_level.

| | |
| --- | --- |
| Adapter name | `netezza` (aliases: `nps`, `puredata`) |
| Runs on | Netezza Performance Server on-premise and on cloud |
| Install | `pip install odcr-netezza` |
| Python driver | `nzpy` |
| Batch filter example | `load_id = '{batch_id}'` |
| Testing | End-to-end tests run when credentials are provided (`ODCR_TEST_NETEZZA`, see [Development](../contributing/development.md)). Unit tests cover the SQL it generates. |

## Create a project

```bash
pip install odcr-netezza
odcr init my_contracts --adapter netezza
cd my_contracts
```

The generated project is also in the repository: [`examples/netezza`](https://github.com/sulfibashy/odcr/tree/main/examples/netezza).

## Connection

```yaml
connections:
  main:
    type: netezza
    host: ${NETEZZA_HOST}
    port: ${NETEZZA_PORT:-5480}
    database: ${NETEZZA_DATABASE}
    schema: ${NETEZZA_SCHEMA:-ADMIN}
    user: ${NETEZZA_USER}
    password: ${NETEZZA_PASSWORD:-}
    security_level: ${NETEZZA_SECURITY_LEVEL:-1}
```

Values like `${NAME}` come from environment variables or a `.env` file next to `odcr.yaml`; `${file:/path}`
reads a secret file. See [Security](../security.md) for TLS and authentication.

## Notes

- Meta tables are created in the current schema with the prefix odcr_meta_.
- TLS: security_level 2 (preferred secured) or 3 (only secured), and ssl_ca for the CA file.
- Not yet tested against a live Netezza: please report anything that does not work.

## Check it

```bash
odcr doctor -C main
odcr run --contract-id orders -C main --batch-id batch-001 --where "load_id = 'batch-001'"
```
