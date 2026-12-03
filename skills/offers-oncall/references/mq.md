# MQ / Kafka investigation (from m-skills `consumer-prep`, the Offers On-Call FAQ 4375511159, and the MQ runbook)

Dashboards: **mq-consumers** `65-TVyl4ka` (Records Consumed Rate per pod/thread, lag), **mq-producers** `65-TVyl4k`.
Namespace → consumer-lag metric family (verified with `prometheus_list_label_values`, 28 Oct 2026):
- Go (`kafka_consumer_lag_value`): `prd-offer-platform-go-consumer`, `prd-offer-platform-go-http` (consumes
  `offer_create_disable_request`), `prd-supplier-optin-consumer`, `prd-supplier-optin-worker`.
- Java (`kafka_consumer_consumer_fetch_manager_metrics_records_lag`): `prd-offers-supplierconsumer`, `prd-offers-supplierworker`,
  `prd-offers-event-service`, `prd-offers-jobscheduler`, `prd-offers-prism-ingestion-service`.
- `prd-offer-platform-redemption-worker` emits no `kafka_consumer_*` / `MQ_*` series: it is a worker, not a Kafka consumer —
  do not query lag for it and do not list it as unchecked.
Query the right family for the namespace; a namespace missing from both lists is resolved with `metadata_server_get_service`.

## PromQL (substitute namespace / topic; windows: 15 min for "now", 24 h for trend)
- **Consumer lag (Go, memcoil/go-core MQ):**
  `sum(kafka_consumer_lag_value{kubernetes_namespace="<ns>", topic=~"<topic|.*>"} >= 0) by (topic)`
- **Consumer lag (Java):** `max(kafka_consumer_consumer_fetch_manager_metrics_records_lag{kubernetes_namespace="<ns>"}) by (topic)`
- **Records consumed rate (Go):**
  `sum(rate(kafka_consumer_records_consumed_rate_value{kubernetes_namespace="<ns>", topic=~"<topic|.*>"})) by (kubernetes_pod_name, topic)`
- **Records consumed rate (Java):** `sum(kafka_consumer_consumer_fetch_manager_metrics_records_consumed_rate{kubernetes_namespace="<ns>"}) by (client_id, topic)`
  (strip the `_mq-{N}` suffix from `client_id` to get the consumer group)
- **Production rate (any producer, incl. event-scheduler topics):** `sum by (MQ_ID) (rate(MQ_SUCCESS_value{MQ_ID=~"<id1>|<id2>"}[1m]))`
  — do NOT use `kafka_producer_producer_topic_metrics_record_send_rate` (JMX-only, misses scheduler topics).
- **Rebalance storm (Pulse `Kafka_Consumer_Rebalancing_Alert`):**
  `sum by (client_id)(label_replace(kafka_consumer_consumer_coordinator_metrics_rebalance_rate_per_hour{kubernetes_namespace="<ns>"}, 'client_id','$1','client_id','(.*)-\\d+$')) > 1000`
  Causes: poll time > `max.poll.interval.ms` (slow processing / downstream latency), missed heartbeats within `session.timeout`,
  members joining/leaving (restarts, deploys, autoscaling).
- **Consumer no-data (Pulse `Consumer_NoData_Alert`):** fetch rate for a `client_id` seen in the last 24 h went to 0 for 5 min:
  `sum by (kubernetes_namespace, client_id)(label_replace((kafka_consumer_consumer_fetch_manager_metrics_fetch_rate{kubernetes_namespace="<ns>"}[24h]) or on() 0,'client_id','$1','client_id','(.*)-\\d+$')) == 0`
  — legit for consumers that are idle > 5 min by design; raise the period on Pulse rather than the threshold.

## Playbook: "is there lag / are offers stuck in the pipeline?"
1. Lag per topic for the consumer namespace (15 min + 24 h trend) → number + direction (growing / draining / flat).
2. Consumed rate per pod vs production rate for the same topic → is it a producer burst or a stalled consumer?
3. Consumer deployable health: pods (`ringmaster_get_application`), restarts/OOM (`elasticsearch_search_k8s_events`),
   ERROR patterns (`elasticsearch_summarize_log_patterns`) — downstream timeouts (offer-platform worker, mCache, Scylla) stall consumers.
4. DLT topics (`<topic>.DLT`) growing = poison messages; the runbook's known fix for offline-offer DLT was the Vault key
   `KAFKA_OFFLINE_OFFER_DLT_AUTO_START=true` on `offers-supplierconsumer` (verify it still applies before suggesting).
5. Broker/cluster-side symptoms (all topics lagging, partition leader churn) → `#platform-mq` with topic + consumer group + window.
6. Offer uploads arrive via Airflow `JOB_V2_backend_offers_*` DAGs (model-airflow) — a failed DAG looks like "no lag, no offers":
   check the DAG run before blaming the consumer.

Report lag as `topic → lag N msgs (Δ over 15 min), consumed X/s vs produced Y/s, ETA to drain ~Z min` — a number and an ETA,
not "please wait".
