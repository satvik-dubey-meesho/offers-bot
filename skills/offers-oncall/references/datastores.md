# Datastore investigation guides (adapted from Khoj's Meesho org prompts, `khoj-ai/app/agents/alpha/prompt_templates/orgs/meesho/databases/`)

Rule from Khoj: **do not fetch DB metrics until evidence gives a concrete reason** (a log pattern or client-side
latency naming the store). Then reconcile client side vs server side before concluding.

## mCache (Redis / Dragonfly) — offers `mcache_id=30`
- Client is backend-agnostic (`memcoil` Go / `mcache-client` Java); the engine is only visible server-side.
- Dashboards: client `a15b905c-76ac-4528-a20c-f600e9e990a3` (keyed by `mcache_id`), Dragonfly `dragonfly_final`,
  Redis Enterprise `jZWX54Nnkdup`.
- Flow: (1) client dashboard for `mcache_id=30`: throughput/latency per op, **IOPS usage vs provisioned ceiling**
  (throttling = very common cause → capacity bump, not a backend fault), failures by `error_type`;
  (2) bridge: `prometheus_list_label_values` label `pc_id`, match `{__name__=~"mcache_ops_value|mcache_ops_total",mcache_id="30"}`;
  (3) `pcacheid=<pc_id>` on `dragonfly_connections_received_total{}` → Dragonfly-backed (scope by `name`, `instance`);
  not found → Redis Enterprise, bridge by `bdb_name` regex on the cache/service name;
  (4) reconcile: high client latency but healthy backend memory/CPU/latency ⇒ path/client (IOPS throttle, pool exhaustion,
  30 ms timeout budget, hot keys, Envoy hop), not the backend.
- `error_type` taxonomy: client/network → `pool_exhausted`, `pool_timeout`, `context_deadline_exceeded`, `request_timeout`,
  `network_*_timeout`, `connection_io`; backend → `oom`, `loading`, `read_only`, `max_clients`, `cluster_down`, `master_down`,
  `moved/ask/try_again`; `cache_miss` is NOT a failure.
- Offers-specific: `context deadline exceeded` on MultiGet (ProductBrand, UserProductSupplier mappings, 30 ms timeout) with
  Scylla fallback is a known steady-state pattern — quantify its share and whether it changed, don't headline it.

## Scylla — cluster `scyl-dmnd-offer-offrnew`, keyspace `offerplatform`
- Self-managed. Dashboard `overview-5-1` (keyed by `cluster`), table-wise `ks-5-1` (`var-ks=offerplatform`).
- Resolve/verify the cluster label: `prometheus_list_label_values` on `scylla_reactor_utilization{}` label `cluster`,
  regex `offer`. Hosts in the repo config are fragments of the cluster name.
- Read: reactor utilization, read/write latency p99, timeouts, compactions, node down. Client-side symptom + healthy
  server = client/path problem.

## Cloud SQL (MySQL / PostgreSQL) — supplier-optin / event-service Java services, if config shows a `msql-*` host
- Dashboard `c451fd5d-1390-4116-af7a-482cc0325681`, keyed by `database_id`.
- Resolve: host prefix from `configs/application-prd.yml` (e.g. `msql-…`), then `prometheus_list_label_values` on
  `stackdriver_cloudsql_database_cloudsql_googleapis_com_database_cpu_utilization{}` label `database_id`, wide regex,
  ignore the BU segment (shared DBs).
- Read CPU, connections, query latency; compare with the service's client-side DB latency.

## Redis (direct, NDP zsets)
- Errors like `i/o timeout` on `GetUpcomingOfferMembers` / `ZRangeByScore` are client-side timeouts; check the Redis
  server dashboard only after client-side evidence; name the cluster from config before querying.
