# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Contracts from several repositories: `contracts:` in odcr.yaml can list several sources (Git repositories or
  folders), for example source contracts for bronze and data product contracts for silver and gold owned by
  different teams. They are read as one; a contract id used in two sources is reported by `odcr lint` and
  `odcr doctor`.
- Docs: odcr and schema registries (Azure Event Hubs, Confluent); contracts in several repositories.

## [0.5.0] - 2026-12-02

### Added
- Sharing data products and exports: a classification ceiling (`odcr.maxClassification`,
  `odcr run --max-classification`, `max_classification=` in the integrations). Columns classified above it, and
  columns outside the contract, fail the run; unclassified columns warn. `classification_levels` in odcr.yaml
  sets your organisation's ladder.
- `odcr diff`: breaking changes between two versions of a contract (removed columns, changed types, dropped
  guarantees, new allowed values, looser SLAs, more sensitive classifications) fail without a new major version.
  `--base REF` compares files or folders with a Git ref; scaffolded CI runs it on pull requests.

## [0.4.1] - 2026-12-02

### Added
- `comparedTo: previousRuns` now also works for `nullValues`, `missingValues`, `duplicateValues` and
  `invalidValues`: the threshold applies to the change from the average of earlier runs (percentage points with
  `unit: percent`). Catches batches that are valid but still wrong, such as a column that is suddenly 40% NULL.

### Changed
- `odcr init` and `odcr generate` write `apiVersion: v3.2.0`. Contracts odcr writes validate against the official
  ODCS v3.1.0 and v3.2.0 JSON schemas, which are part of the test-suite; v3.0 to v3.2 contracts are all read.

## [0.4.0] - 2026-11-30

### Added
- **Dagster:** contracts as asset checks (`odcr_asset_check`): results next to the asset, broken contracts block
  downstream assets, warnings and observe mode do not; plus `odcr_contract_op` / `odcr_reconcile_op` for op jobs.
- **Prefect:** `odcr_contract_gate` and `odcr_reconcile` tasks, with a Markdown artifact per run.
- **Luigi:** `OdcrContractTask` and `OdcrReconcileTask`, with a JSON marker so passed batches are not re-checked.
- **Templates** for Kestra, Argo Workflows, Apache DolphinScheduler, Jenkins and GitLab CI (`templates/`), and
  docs for Flyte, Mage and Windmill.
- `odcr.integrations.core`: `contract_gate`, `reconcile_gate`, `check`, `markdown`, `metadata` — the gate every
  integration shares, with the same behaviour as `odcr run` (meta connection, contract repository, policies).

### Changed
- The Airflow operators use the shared gate: they now follow the meta connection and accept `window`, `grace` and
  `mode`.
- The container image's entrypoint passes through commands from schedulers (`/bin/sh -c ...`), so the image
  works as a step in Kestra, Argo, GitLab, Jenkins and Azure DevOps.

## [0.3.2] - 2026-11-30

### Added
- **Per-partition fingerprints in reconciliation:** `partitionBy: order_date` (or `{source: ..., target: ...}`)
  compares every check per partition value in one `GROUP BY` query per side, and names the partitions that differ.
  Catches differences that cancel out in a batch total, and decimal scale drift. Partition values are normalised
  across engines (dates vs midnight timestamps, `42` vs `42.0`, CHAR padding).
- **`emptyCount`** reconciliation check: empty and blank strings, next to `nullCount` — for NULL-versus-''
  conversions between engines (Oracle stores '' as NULL).
- **IBM Netezza** adapter: `pip install odcr-netezza` (IBM's nzpy driver). Not yet tested against a live
  Netezza: testers welcome.
- Docs: per-partition reconciliation, NULL versus empty string, decimal scale drift.

## [0.3.1] - 2026-11-29

### Added
- **Observe mode:** every check runs, results are logged and owners alerted, but nothing stops the pipeline;
  failures show as warnings "observe mode, would stop the pipeline". For rolling out new contracts and for dev /
  test. Chosen by `odcr run --mode`, the contract (`customProperties` `odcr.mode`), the contract's ODCS
  `status` (`draft` / `proposed` observe, `active` enforces) or the environment policy.
- **Policies per environment** in odcr.yaml: `environment: ${ODCR_ENV:-prod}` selects one of `policies`
  (`mode`, `fail_on_warn`, `schema_checks`).
- **Configurable schema check severities:** `missing_columns`, `type_mismatch` and `extra_columns` as `error`,
  `warning` or `ignore` — defaults in odcr.yaml, per environment, or per contract (`odcr.missingColumns`,
  `odcr.typeMismatch`, `odcr.extraColumns`).
- `RunResult.blocks()` and `mode`; the Airflow operator and generated job scripts follow the policy.
- Docs: "Stop or alert".

## [0.3.0] - 2026-11-28

### Added
- **Freshness and retention** from the contract's ODCS `slaProperties`: `latency` (or `freshness`) checks the
  age of the newest row, `retention` the oldest. `value` warns and `valueExt` fails; units from seconds to years;
  `element` / `slaDefaultElement` names the timestamp column. Works on every adapter; `timezone:` on a connection
  for local-time timestamps; `odcr run --no-sla` skips them.
- **Event-time windows with a grace period for late data:** `odcr run --window order_date:2026-11-27 --grace 2h`
  (or `event_ts:2026-11-27T10:00/1h`). While the window is still within its grace period, failed completeness
  checks are warnings; after it they fail. Other rules fail straight away.
- **Volume against history:** `metric: rowCount` with `arguments: {comparedTo: previousRuns}` compares the batch
  with the average of earlier passed runs (`mustBeBetween: [50, 200]` percent), catching partial loads.
- **`odcr generate`:** a first ODCS contract from an existing table, collection, file or topic — types from the
  catalog; `required`, `unique` and value lists from profiling the data. Also `odcr.generate_contract()`.
- Docs: "Freshness, late data and completeness" and "Contracts from existing data".
- Docs: "Where and when odcr runs" — the four gates (files, batch, streaming, reconcile) and scenarios for Windows /
  SQL Server Agent, Linux / cron / Airflow, Azure Data Factory, Databricks, streaming / CDC, events, AWS / GCP and
  Kubernetes, with flow diagrams.
- SQL Server: Windows authentication with `trusted_connection: yes` (no user or password).
- Container image `ghcr.io/sulfibashy/odcr` (linux/amd64 and linux/arm64) with odcr, every driver and the
  Microsoft ODBC Driver 18, published on every release: `docker run ghcr.io/sulfibashy/odcr odcr run ...`.

## [0.2.2] - 2026-11-27

### Added
- One package per connector, like dbt adapters: `pip install odcr-postgres`, `odcr-snowflake`, `odcr-databricks`,
  `odcr-sqlserver`, `odcr-synapse`, `odcr-fabric`, `odcr-files`, `odcr-mongodb`, ... and `odcr-all`. No brackets or
  quotes needed (zsh on macOS treats `odcr[postgres]` as a pattern). `pip install "odcr[postgres]"` still works.
- `odcr adapters`, `odcr init` and every error message now show the `odcr-<platform>` package to install.

- 8 new adapters (26 in total), each with its own package and reference project:
  - **Streaming:** `odcr-kafka` (Apache Kafka, Confluent, MSK, Redpanda, Aiven) and `odcr-eventhubs` (Azure Event
    Hubs over its Kafka endpoint, with Entra ID — no stored secret). The topic is the object; each run checks the
    messages that arrived since the last run, then commits the offsets. `mock: true` runs an in-memory broker.
  - **Warehouses and on-premise:** `odcr-teradata`, `odcr-saphana`, `odcr-vertica`, `odcr-clickhouse`
    (also embedded through chDB).
  - **Hadoop:** `odcr-hive` (Hive and Spark SQL Thrift server) and `odcr-impala`.
- New aliases: Greenplum, CockroachDB, YugabyteDB, TimescaleDB, Citus (PostgreSQL); SingleStore, PlanetScale (MySQL);
  Delta Lake and Iceberg tables in storage through the files adapter (`delta_scan`, `iceberg_scan`).
- ClickHouse and Kafka run end-to-end in CI; Kafka also runs against the in-memory broker on every OS.

### Changed
- Synapse and Fabric have their own `synapse` and `fabric` extras.

## [0.2.1] - 2026-11-27

### Added
- `odcr destroy [folder]`: deletes a project created by `odcr init`. It shows what will be deleted (including
  files you added, such as `.env`), asks you to type the project name, never touches database tables, and refuses
  folders that are not odcr projects or that you are currently inside. `--yes` skips the question for scripts.
- Email without stored passwords: `mail.provider` = `smtp-relay`, `microsoft365` (Microsoft Graph with Entra ID
  managed identity / workload identity / `az login`), `aws-ses` (IAM role), or `smtp` / `gmail` with the password
  in the OS keychain. `odcr init` asks how email is sent (`--mail`, `--mail-from`, `--alerts-email`).
- `odcr secret set|check|delete NAME` and `${keyring:NAME}` in configs: secrets in the macOS Keychain, Windows
  Credential Manager or Linux Secret Service.
- Contracts from any Git repository per command: `--contracts <folder or Git URL>`, `--contracts-ref`, or
  `ODCR_CONTRACTS` / `ODCR_CONTRACTS_REF`; `odcr lint <git url>` works without a project; `token_user` for GitLab.
- `odcr init` adds pipeline templates (ingestion → contract gate → transformation) for Azure DevOps and GitHub
  Actions in `pipelines/`.
- Documentation: architecture and flow diagrams, running in pipelines, command overview.
- `odcr doctor` shows the connection settings it uses (host, database, user; never the password).
- `odcr init` writes `.odcr/project.json`, which marks the folder as an odcr project.

### Fixed
- `odcr init --adapter <name>` no longer asks for the adapter again in interactive mode; `--name` skips the
  project-name question too.
- A mistyped adapter name (e.g. `postgress`) now suggests the right one.
- `${VAR:-default}` now uses the default when the variable is set but empty (as in the shell), so an empty
  `SMTP_HOST=` in `.env` no longer breaks email.
- Email alerts without a mail server now say so clearly (set `SMTP_HOST`) instead of "please run connect() first".
- New projects no longer print the summary twice (the console alert is left out of the generated config).
- `odcr init` without a folder creates a new folder named after the project (like `dbt init`), instead of
  `odcr_project`; nothing is ever written into the current folder itself.

## [0.2.0] - 2026-11-27

### Added
- 18 adapters: DuckDB, SQLite, files (local, ADLS Gen2, Blob, S3, GCS, MinIO), PostgreSQL, MySQL/MariaDB,
  SQL Server/Azure SQL, Azure Synapse, Fabric Warehouse, Oracle, IBM Db2, Trino/Starburst/Presto, Snowflake,
  Databricks (Azure, AWS, GCP), BigQuery, Redshift, Athena, MongoDB, Azure Cosmos DB.
- `odcr init`: interactive project scaffolding (like `dbt init`) with config, `.env.example`, contracts,
  reconciliations, seeds, job wrappers for Linux/macOS/Unix and Windows, tests and CI for GitHub and Azure DevOps.
- Central contract repository: `contracts.path` or `contracts.git` (cloned and refreshed); `--contract-id` and
  `--for-object` lookup; `odcr contracts`; `odcr lint` on folders.
- `odcr watch`: check every new file or batch the moment it lands; processed batches are remembered.
- `odcr adapters`, `odcr doctor`, `odcr seed`.
- Notifications: Microsoft Teams (Adaptive Cards), Google Chat, Discord, PagerDuty, Opsgenie; SMTP with STARTTLS
  or implicit TLS; custom CA bundles and proxies.
- `meta.connection`: store results on another platform (for read-only sources).
- Custom quality rules per engine (`engine: mongodb`, `engine: cosmosdb`); rules for other engines are skipped.
- `${file:/path}` secrets and automatic `.env` loading.
- Airflow operators: `OdcrContractOperator`, `OdcrReconcileOperator`, `OdcrCheckpointOperator`.
- Reference project per adapter in `examples/`; documentation site; Dockerfile; release workflow with PyPI
  trusted publishing.
- CI on Windows, macOS and Linux; end-to-end tests against PostgreSQL, MySQL, MariaDB, SQL Server, Oracle, Trino
  and MongoDB; cloud end-to-end tests when credentials are configured.

### Changed
- Minimum Python version is 3.10.
- SQL Server connections encrypt and verify the server certificate by default.

## [0.1.0] - 2026-11-26

### Added
- First public version: ODCS v3 contracts, schema and quality checks, quarantine, notifications (Slack, Teams,
  email, webhook), meta tables, reconciliation, end-to-end tracing; PostgreSQL, MySQL and SQL Server adapters.
