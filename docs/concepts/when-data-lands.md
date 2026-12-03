# Checking data the moment it lands

How data arrives does not matter. What matters is the **load unit** and where it lands.

| Ingestion | Load unit (`batch_id`) | Lands in |
| --- | --- | --- |
| Batch file / ETL load | file name or load id | ADLS / S3 / GCS / folder, or a table |
| CDC (IBM CDC, Debezium, ADF, GoldenGate) | transaction batch or time window | a table (bronze / staging) |
| Streaming (Event Hub, Kafka, Kinesis) | offset range or Spark `epoch_id` | a Delta / Iceberg table or files |
| Queues (Service Bus, SQS, MQ) | message batch id | a table or files |

## Three ways to trigger the check

**1. Right after the load, from the pipeline** (recommended): the job that lands data calls odcr and stops
on exit code 1.

```bash
odcr run --contract-id orders --batch-id "$LOAD_ID" --where "load_id = '$LOAD_ID'" --pipeline orders --stage bronze
```

**2. Watch for new data** — a small always-on service, or a scheduler running `--once`:

```bash
odcr watch --contract-id orders --batch-column load_id --interval 60     # tables: every new load_id
odcr watch --contract-id orders -C lake --once                           # files: every new file in the glob
```

Processed batches are remembered in the `pipeline_events` meta table, so nothing is checked twice, even after a
restart.

**3. Storage events** — Azure Event Grid (Blob Created), S3 Event Notifications or a Databricks file arrival
trigger start a Function / Lambda / job that runs `odcr run --for-object <path that arrived>`.

## Files in ADLS, S3, GCS or a landing folder

```yaml
connections:
  lake:
    type: files
    storage: azure                         # local | azure | s3 | gcs
    account_name: ${AZURE_STORAGE_ACCOUNT}  # auth: managed identity / az login by default
```

```yaml
schema:
  - name: orders
    physicalName: abfss://landing@mylake.dfs.core.windows.net/orders/*/*.parquet
```

Files are read in place (DuckDB engine), so checking needs no loading and no cluster.

## Streaming micro-batches (Spark)

```python
def check(batch_df, epoch_id):
    batch_id = f"epoch-{epoch_id}"
    batch_df.withColumn("load_id", F.lit(batch_id)).write.mode("append").saveAsTable("bronze.orders")
    with get_adapter(config.connection("main")) as db:
        result = run_contract(contract, db, config, batch_id=batch_id,
                              where=f"load_id = '{batch_id}'", pipeline="orders_stream", stage="bronze")

stream.writeStream.foreachBatch(check).start()
```

## CDC, Event Hubs and Kafka

The batch flow stays the same; two things change when data never stops arriving:

- **the load unit** becomes a time window or a micro-batch instead of a file or a load;
- **"stop"** no longer means stopping the source. A stream keeps flowing, so a failed check stops the data from
  being **published** to downstream tables, and the owners are alerted.

| Pattern | Load unit | What a failed check does | Latency |
| --- | --- | --- | --- |
| CDC into a staging / bronze table | a commit-time window or the CDC bookmark | the window is not merged into silver | minutes |
| Kafka / Event Hubs, read directly | everything since odcr's last committed offset | alerts (producers and consumers keep running) | minutes |
| Stream into a table (Spark, Databricks) | the micro-batch (`epoch_id`) | the batch is not published downstream | seconds to minutes |

### 1. CDC into a table

```mermaid
flowchart LR
  SRC[(Source DB)] --> CDC["IBM CDC / Debezium /<br/>ADF / GoldenGate"] --> B[("bronze / staging<br/>change records")]
  B --> G{{"contract gate<br/>every 15 min,<br/>--window commit_ts:..."}}
  G -- pass --> M["merge into silver"] --> S[(silver)]
  G -- fail --> A["window stays in bronze<br/>owners alerted"]
  SRC -. "reconcile per day" .- S
```

```bash
odcr run --contract-id orders_cdc --window "commit_ts:2026-12-02T10:00/15m" --grace 5m \
  --where "op <> 'D'"
```

Change records are not plain rows, so write the contract for them:

- a key appears several times when it is updated: check uniqueness on (key, commit sequence), or check `unique`
  on the merged silver table instead;
- deletes carry empty after-images: leave them out with `--where "op <> 'D'"` (or your CDC's operation column);
- reconcile source and target per day ([Reconciliation](reconciliation.md)): it catches lost changes, the most
  common silent CDC failure.

Run the gate from Airflow every N minutes, or let `odcr watch --batch-column <bookmark column>` pick up each new
batch.

### 2. Kafka or Event Hubs, read directly

```mermaid
flowchart LR
  P[Producers] --> TOP[("topic / event hub")]
  TOP --> C["your consumers<br/>(unchanged)"]
  TOP --> O["odcr, its own consumer group<br/>reads new messages up to the end,<br/>checks them in an in-memory DuckDB"]
  O -- "commit offsets" --> TOP
  O -- "fail or warn" --> A[alert owners]
  O -. logged .-> MT[(odcr_meta)]
```

The [Kafka](../adapters/kafka.md) and [Event Hubs](../adapters/eventhubs.md) adapters read as their own consumer
group, separate from your consumers. Each run reads every message since odcr's last committed offset, up to the
end of each partition, runs the contract's checks on them, then commits the offsets, so nothing is checked twice.

It cannot block producers or other consumers: this pattern alerts. What it adds to Schema Registry, which checks
the shape of each message:

- content rules: allowed values, no negative amounts, no duplicate keys within a window;
- freshness: how old the newest message is;
- volume: messages per window against earlier windows.

Run it as an Airflow task every few minutes, or as `odcr watch`.

### 3. A stream into a table (Spark Structured Streaming, Databricks)

```mermaid
flowchart LR
  EH[("Event Hubs / Kafka")] --> SP["Spark stream<br/>foreachBatch"]
  SP --> B[("bronze<br/>load_id = epoch-N")]
  B --> G{{"contract gate<br/>on epoch-N"}}
  G -- pass --> S["silver reads only<br/>passed batches"]
  G -- fail --> Q["batch quarantined<br/>owners alerted"]
```

This is the closest to the batch gate: write each micro-batch to bronze tagged with its `epoch_id`, call the gate
on that batch (the `foreachBatch` example [above](#streaming-micro-batches-spark)), and let silver read only the
batches that passed. The `validation_runs` and `quarantine_log` meta tables record which ones did.

### What odcr does not do

odcr checks a batch or a window, so problems are caught within seconds to minutes, not per event. Rejecting a
single bad event in flight belongs in the producer, the schema registry or the stream processor; odcr then checks
what actually landed. How the two fit together: [odcr and schema registries](odcr-and-schema-registries.md).
