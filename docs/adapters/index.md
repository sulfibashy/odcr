# Adapters

One adapter per platform, each published as its own package: `pip install odcr-snowflake odcr-databricks`,
or everything with `pip install odcr-all`. (`pip install "odcr[snowflake]"` works too.) `odcr adapters` shows
which drivers are installed.

| Platform | Adapter | Where | Install | End-to-end tests |
| --- | --- | --- | --- | --- |
| [DuckDB](duckdb.md) | `duckdb` | local, MotherDuck | `pip install odcr-duckdb` | CI |
| [Files: ADLS, S3, GCS, local](files.md) | `files` | local, network shares, Azure ADLS Gen2/Blob, AWS S3, GCP GCS, MinIO | `pip install odcr-files` | CI |
| [SQLite](sqlite.md) | `sqlite` | local | `pip install odcr` | CI |
| [PostgreSQL](postgres.md) | `postgres` | on-premise, AWS RDS/Aurora, Azure, GCP Cloud SQL/AlloyDB | `pip install odcr-postgres` | CI |
| [MySQL / MariaDB](mysql.md) | `mysql` | on-premise, AWS RDS/Aurora, Azure, GCP Cloud SQL | `pip install odcr-mysql` | CI |
| [SQL Server / Azure SQL](sqlserver.md) | `sqlserver` | on-premise, Azure SQL Database, Azure SQL Managed Instance, AWS RDS | `pip install odcr-sqlserver` | CI |
| [Azure Synapse Analytics](synapse.md) | `synapse` | Azure | `pip install odcr-synapse` | with credentials |
| [Microsoft Fabric Warehouse](fabric.md) | `fabric` | Azure | `pip install odcr-fabric` | with credentials |
| [Oracle Database](oracle.md) | `oracle` | on-premise, Oracle Cloud (Autonomous), AWS RDS | `pip install odcr-oracle` | CI |
| [IBM Db2](db2.md) | `db2` | on-premise, IBM Cloud | `pip install odcr-db2` | with credentials |
| [Trino / Starburst / Presto](trino.md) | `trino` | on-premise, Starburst Galaxy, AWS EMR | `pip install odcr-trino` | CI |
| [ClickHouse](clickhouse.md) | `clickhouse` | on-premise, ClickHouse Cloud, Altinity, Aiven; embedded with chDB | `pip install odcr-clickhouse` | CI |
| [Vertica](vertica.md) | `vertica` | on-premise, AWS, Azure, GCP (Eon mode) | `pip install odcr-vertica` | with credentials |
| [Teradata Vantage](teradata.md) | `teradata` | on-premise, VantageCloud on AWS, Azure, GCP | `pip install odcr-teradata` | with credentials |
| [SAP HANA](saphana.md) | `saphana` | SAP HANA Cloud, on-premise, SAP Datasphere | `pip install odcr-saphana` | with credentials |
| [Apache Hive / Spark SQL](hive.md) | `hive` | on-premise Hadoop, Cloudera CDP, Amazon EMR, Google Dataproc, Azure HDInsight | `pip install odcr-hive` | with credentials |
| [Apache Impala](impala.md) | `impala` | Cloudera CDP / CDH, on-premise | `pip install odcr-impala` | with credentials |
| [IBM Netezza](netezza.md) | `netezza` | Netezza Performance Server on-premise and on cloud | `pip install odcr-netezza` | with credentials |
| [Snowflake](snowflake.md) | `snowflake` | AWS, Azure, GCP | `pip install odcr-snowflake` | with credentials |
| [Databricks](databricks.md) | `databricks` | Azure, AWS, GCP | `pip install odcr-databricks` | with credentials |
| [Google BigQuery](bigquery.md) | `bigquery` | GCP | `pip install odcr-bigquery` | with credentials |
| [Amazon Redshift](redshift.md) | `redshift` | AWS | `pip install odcr-redshift` | with credentials |
| [Amazon Athena](athena.md) | `athena` | AWS | `pip install odcr-athena` | with credentials |
| [Apache Kafka](kafka.md) | `kafka` | on-premise, Confluent Cloud, Amazon MSK, Aiven, Redpanda, IBM Event Streams | `pip install odcr-kafka` | CI |
| [Azure Event Hubs](eventhubs.md) | `eventhubs` | Azure | `pip install odcr-eventhubs` | with credentials |
| [MongoDB](mongodb.md) | `mongodb` | on-premise, MongoDB Atlas, Amazon DocumentDB, Azure Cosmos DB for MongoDB | `pip install odcr-mongodb` | CI |
| [Azure Cosmos DB (NoSQL)](cosmosdb.md) | `cosmosdb` | Azure | `pip install odcr-cosmosdb` | with credentials |

**ETL and orchestration tools** (Informatica, Ab Initio, Azure Data Factory, SSIS, Airflow, Databricks Workflows)
are not adapters: they call odcr when data lands. See [Integrations](../integrations/index.md).

Missing a platform? [Adding an adapter](../contributing/adding-an-adapter.md) takes about 50 lines.
