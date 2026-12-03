# odcr and schema registries

**Short answer:** a schema registry (Azure Event Hubs Schema Registry, Confluent Schema Registry, AWS Glue Schema
Registry, Apicurio) keeps producers and consumers of a stream **able to read each other's messages**. It checks
the *shape* of each message when it is serialized, and the *compatibility* of a new schema version with the old
ones. odcr checks whether the data that **arrived is right and complete**: values, keys, row counts, freshness,
classification and the totals between systems, per batch or window, on the stream and after it has landed.

Use the registry for the shape of every event in flight. Use odcr for the agreement about the data as a whole,
on every layer and every platform it passes through.

```mermaid
flowchart LR
    P[Producer app<br/>or CDC] -->|serialize with schema id| R[(Schema registry<br/>shape + compatibility)]
    P --> T[[Event Hub / Kafka topic]]
    T -->|odcr run on the topic<br/>JSON, per micro-batch| G1{{odcr: values, keys,<br/>volume, freshness}}
    T --> L[(Bronze table<br/>Capture / Spark / CDC)]
    L --> G2{{odcr gate per batch<br/>or window}}
    G2 --> S[(Silver / gold)]
    S --> G3{{odcr data product gate}}
    G3 --> C[Consumers]
    L <-.->|odcr reconcile| SRC[(Source database)]
```

## What each one checks

| | Schema registry | odcr |
|---|---|---|
| **Unit checked** | One message, as it is written (and read) | A batch, micro-batch or time window of rows |
| **Structure** | Field names and types, required vs optional (Avro, JSON Schema, Protobuf) | Columns, types, required, primary keys, extra columns, physical names |
| **Schema changes** | Compatibility modes (backward, forward, full, none) on every new version | `odcr diff` in the pull request: breaking vs minor changes against the version on `main` |
| **Values** | Only what the format can express (enums, Protobuf / JSON Schema constraints). Confluent's data contract rules add field rules in CEL on its Enterprise / Cloud Advanced tiers, run by the clients | Valid values, ranges, patterns, uniqueness, null and duplicate rates, custom SQL, trend against previous runs |
| **Completeness** | No: it never sees how many events were sent | Row counts, expected volumes, reconciliation of source and target totals, `odcr trace` across stages |
| **Freshness / SLA** | No | `slaProperties`: latency, frequency, late data, windows that never arrived |
| **Classification** | Confluent can tag fields (PII); Azure has no field tags | Ceiling per contract (`odcr.maxClassification`): restricted columns never reach a shared product |
| **Where it runs** | Inside the producer and consumer serializers; streams only | Anywhere data lands: topics, tables, files, 27 platforms; no change to the producer |
| **Bad data** | The serializer refuses to write (or, in Confluent, a rule can send it to a dead-letter topic) | The batch is stopped or quarantined (`enforce`), or alerted on (`observe`), with history in the meta tables |
| **Who reads it** | Developers, through the registry's API and the client libraries | Producers, consumers, data owners and auditors: an open ODCS YAML file in Git, reviewed in pull requests |

## Why you still want both

1. **A valid message can still be wrong data.** The registry accepts `{"amount": -9999, "currency": "XXX"}`
   if the types fit. A contract rule (`amount >= 0`, `currency in (SEK, EUR, USD)`) catches it.
2. **A registry cannot see what is missing.** If the CDC connector stops, or a partition lags, there are no
   messages to reject. odcr's freshness and volume checks, and `odcr reconcile` against the source table, are
   what notice the gap.
3. **The registry stops at the topic.** Once Event Hubs Capture or Spark writes the events to bronze, and dbt or
   a notebook turns them into silver and gold, no registry is involved. The same ODCS contract (or a data
   product contract per layer) keeps checking there.
4. **Not every source has a registry.** Files, SFTP drops, database extracts, SSIS and Informatica loads use the
   same contracts and the same history as the streams.
5. **Compatibility is not agreement.** Backward-compatible changes (deleting a field, adding an optional field)
   can still break a consumer's report. `odcr diff` shows the change as breaking or minor in the pull request,
   where the consumer is a reviewer.

## Using them together

- **Keep the registry** on the topic. It is the right place to stop a malformed event before anyone reads it.
- **Write the ODCS contract for the same data** and let it describe the columns the registry schema has; review
  both in the same pull request when the event changes. `odcr generate` can start the contract from a sample of
  the landed table.
- **Check the topic** with the [Kafka](../adapters/kafka.md) or [Event Hubs](../adapters/eventhubs.md) adapter when the messages are JSON.
  It reads with its own consumer group, so producers and your real consumers are not affected.
- **Check after landing** when the messages are Avro or Protobuf: the adapter reads JSON values only today, so
  run the gate on the bronze table that Event Hubs Capture, Spark or your CDC tool writes, per batch or window
  ([CDC, Event Hubs and Kafka](when-data-lands.md#cdc-event-hubs-and-kafka)).
- **Reconcile** the landed table against the source database for each window, so nothing lost in between goes
  unnoticed.

```bash
# on the topic (JSON messages), every few minutes
odcr run --contract-id payments_events --mode observe

# after Capture / Spark has written the window to bronze
odcr run --contract-id payments_bronze --batch-id 2026-12-03T08:00 \
         --where "_window = '2026-12-03T08:00'" --mode enforce
odcr reconcile reconcile/payments_core_vs_bronze.yaml --batch-id 2026-12-03T08:00
```

## In one sentence

The schema registry makes sure every event **can be read**; odcr makes sure the data that arrived **is what was
agreed**: correct, complete, on time and allowed to be where it is.

See also: [When data lands](when-data-lands.md) · [odcr and dbt tests](odcr-and-dbt.md) ·
[Layers and data products](layers-and-data-products.md)
