# Offers team — service inventory (metadata-server, 27 Oct 2026)

Team `offers`, BU `supply`. `app_name` = Ringmaster/Pulse name = k8s namespace `prd-<app_name>`.
Envoy cluster = `prd-<app_name>_prd-<app_name>-primary_80` (canary: `…-canary_80`), `cluster="gke-supply-prd-ase1a"`.

| app_name | repo | lang | kind | primary / secondary owner |
|---|---|---|---|---|
| offer-platform | offer-platform-go | Go | gRPC — main read path, ~70–110k rps | om.maind / padam.mantry |
| offer-platform-ranking | offer-platform-go | Go | gRPC, ~35–50k rps | om.maind / padam.mantry |
| offer-platform-go-http | offer-platform-go | Go | HTTP, ~3k rps | om.maind / padam.mantry |
| offer-platform-cart | offer-platform-go | Go | gRPC, ~1.7k rps | om.maind / padam.mantry |
| offer-platform-go-consumer | offer-platform-go | Go | MQ consumer | om.maind / padam.mantry |
| offer-platform-redemption-worker | offer-platform-go | Go | worker (no Kafka consumer metrics — do not query lag) | om.maind / padam.mantry |
| offer-platform-indexer-temp | offer-platform-go-old | Go | gRPC (legacy) | rohit.ranjan / ashish.gupta |
| offer-platform-internal | offer-platform (Java) | Java 8 | HTTP, ~40 rps | atul.parthasarathy / hriday.gupta |
| offer-platform-supply | offer-platform (Java) | Java 8 | HTTP, ~120 rps | atul.parthasarathy / hriday.gupta |
| offer-platform-worker-supply | offer-platform (Java) | Java 8 | HTTP worker | atul.parthasarathy / hriday.gupta |
| supplier-optin-admin / -panel | supplier-optin-go | Go | HTTP + producer | garima.khatri / gaurav1 |
| supplier-optin-consumer / -worker | supplier-optin-go | Go | consumer (+worker) | garima.khatri / gaurav1 |
| offers-supplieroptin / -supplieradmin | supplier-optin (Java) | Java 8 | HTTP (legacy) | vivek.s / gaurav1 |
| offers-supplierconsumer / -supplierworker | supplier-optin (Java) | Java 8 | consumers (legacy) | vivek.s / gaurav1 |
| supplier-consent-manager | supplier-optin (Java) | Java 8 | HTTP + consumer | vivek.s / gaurav1 |
| offers-event-service-go | meesho-event-service-go | Go | HTTP | gaurav1 / rohit.ranjan |
| offers-event-service | meesho-event-service (Java) | Java 8 | HTTP + producer + consumer | gaurav1 / rohit.ranjan |
| meesho-event-service-cron | meesho-event-service (Java) | Java 8 | scheduler | nishita.singh / rohit.ranjan |

Ringmaster `prd-offer-platform`: primary vivek.s, secondary atul.parthasarathy; HPA min 14 / max 1500, CPU target 41%.
Go services: Go Core dashboard `b0476ac0-e909-4eb5-a35c-44201cec6b38` (`service="<app_name>"`).
Java services: Java common dashboard `728956c3-1678-4c92-b43e-5264879201f8`.

Datastores (from the on-call runbook): Scylla cluster `scyl-dmnd-offer-offrnew`, keyspace `offerplatform`;
mCache `mcache_id=30` (ns `prd-offer-platform-internal`); Redis zsets for NDP (`GetUpcomingOfferMembers` / `ZRangeByScore`);
MQ topics incl. `sp_offline_create_offer_topic` (+ `.DLT`); Airflow jobs `JOB_V2_backend_offers_*` on model-airflow.
Config lives in each repo under `configs/application-prd.yml` / `-dyn-prd.yml` — read with Smaran/UCL when a key matters.
