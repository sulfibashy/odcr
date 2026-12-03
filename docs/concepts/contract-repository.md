# The central contract repository

The one prerequisite for odcr is a **central repository of data contracts**: ODCS YAML files, one per dataset,
reviewed through pull requests like code. Producers change a contract in a pull request; consumers review it;
CI validates it (`odcr lint`); every pipeline that lands data enforces the version on `main`.

```text
data-contracts/                    (a Git repository: GitHub, Azure DevOps, GitLab, Bitbucket)
├── contracts/
│   ├── sales/orders.odcs.yaml
│   ├── sales/customers.odcs.yaml
│   └── finance/ledger.odcs.yaml
└── .github/workflows/contracts.yml   odcr lint contracts  (created by odcr init)
```

## Point odcr at it

```yaml
# odcr.yaml — a folder (local, mounted, or a network share)
contracts:
  path: contracts

# or straight from Git: cloned into a local cache and refreshed on every run
contracts:
  git: https://github.com/acme/data-contracts.git      # SSH works too: git@github.com:acme/data-contracts.git
  ref: main
  path: contracts
  token_env: GIT_TOKEN                                  # HTTPS token for private repositories (optional)
```

The cache lives in `~/.cache/odcr` (override with `ODCR_CACHE_DIR`). Git must be installed for the `git:` form.

Any Git host works — GitHub, Azure Repos (`https://dev.azure.com/<org>/<project>/_git/<repo>`), GitLab,
Bitbucket, on-premise servers — and the source can be overridden per command or per pipeline:

```bash
odcr run --contracts https://dev.azure.com/acme/data/_git/contracts --contracts-ref release/2026-11 --contract-id orders
ODCR_CONTRACTS=git@github.com:acme/data-contracts.git odcr contracts
odcr lint https://github.com/acme/data-contracts.git          # validate a repository without any project
```

Authentication and pipeline examples: [Running in pipelines](../getting-started/pipelines.md).

## Finding a contract

```bash
odcr contracts                                    # list: id, version, objects, file
odcr run --contract-id orders                     # by id
odcr run --for-object sales.orders                # by the table it describes
odcr run --for-object abfss://landing@lake.dfs.core.windows.net/orders/2026/11/26/part-1.parquet   # file globs match
odcr lint                                         # validate the whole repository
```

Contract ids must be unique; `odcr lint` and `odcr doctor` report duplicates and invalid files. Contracts can
also come from [several repositories](#contracts-in-several-repositories), for example source contracts and
data product contracts owned by different teams.

## Contracts in several repositories

Contracts usually belong to the team that owns the data, so they often live in **different repositories or
Azure DevOps projects**: source contracts for bronze next to the ingestion team's pipelines, data product
contracts for silver and gold next to the domain team's dbt project. odcr supports both set-ups.

```mermaid
flowchart LR
    subgraph A[Azure DevOps project: Ingestion]
      RA[(repo: source-contracts<br/>bronze)]
    end
    subgraph B[Azure DevOps project: Customer domain]
      RB[(repo: product-contracts<br/>silver + gold)]
    end
    RA -->|odcr lint + odcr diff<br/>in its own PRs| RA
    RB -->|odcr lint + odcr diff<br/>in its own PRs| RB
    RA --> P1[Ingestion pipeline<br/>bronze gate]
    RB --> P2[dbt / Databricks job<br/>silver + gold gates]
    RA --> P3[One Airflow DAG<br/>reading both]
    RB --> P3
    P1 --> M[(Shared odcr meta tables<br/>history, quarantine, trace)]
    P2 --> M
    P3 --> M
```

**One repository per pipeline.** Each pipeline points at the repository it needs, in its own `odcr.yaml` or on
the command line. Nothing else is needed:

```bash
odcr run --contracts https://dev.azure.com/acme/Ingestion/_git/source-contracts --contract-id crm_customers
odcr run --contracts https://dev.azure.com/acme/Customer/_git/product-contracts --contract-id customer_revenue
```

**Several repositories in one project.** When one job (an Airflow DAG running bronze to gold, a platform-wide
`odcr doctor`, a monitoring job) needs contracts from more than one repository, list them under `contracts:`:

```yaml
# odcr.yaml
contracts:
  - name: sources                       # bronze: owned by the ingestion team
    git: https://dev.azure.com/acme/Ingestion/_git/source-contracts
    ref: main
    path: contracts
    token_env: ADO_TOKEN
  - name: products                      # silver and gold data products: owned by the domain team
    git: https://dev.azure.com/acme/Customer/_git/product-contracts
    ref: main
    path: contracts
    token_env: ADO_TOKEN
  - name: local                         # a folder works too
    path: extra-contracts
```

All sources are read as one: `--contract-id`, `--for-object`, `odcr contracts`, `odcr lint` and the Airflow
operators find a contract in any of them. A contract id must be **unique across all sources**; the same id in
two repositories is reported by `odcr lint` and `odcr doctor` and never silently shadows the other. Prefix ids
by domain or layer (`crm_customers_bronze`, `customer_revenue`) to keep them apart.

What stays separate, and what is shared:

| | Per repository | Shared |
|---|---|---|
| Ownership and review | CODEOWNERS / branch policies of each repository: the team that owns the data approves its contract | |
| CI | `odcr lint` and `odcr diff --base origin/main` in each repository's own pull requests (created by `odcr init`) | |
| Releases | Each source can pin its own `ref` (a branch or a tag), so the product team can move at its own pace | |
| Access | Each source can use its own `token_env` (a PAT or a pipeline token with read access to that repository) | |
| Results | | One meta store: run history, quarantine, `odcr trace` and reconciliation across layers, whichever repository the contract came from |

`--contracts` on the command line, or `ODCR_CONTRACTS`, still overrides the configured sources with one
repository for that command.
