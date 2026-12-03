# supplier-optin-go — what on-call must know (from the repo's CLAUDE.md, docs/architecture.md, docs/acronyms.md, Oct 2026)

**Purpose:** reliability-first discount-submission orchestration for supplier opt-in programs. A supplier opts in to a
program/event, submits a discount template (batch / bulk / sync), and the service orchestrates the submission through a
task + work-unit **state machine**, creating offers via offer-platform-go and shipping product enrichment to mSearch (ES).
It does NOT own offers (offer-platform-go), payments (supplier-payment), catalog data (product-amplifyr / taxonomy) or
event/program metadata (meesho-event-service-go, read through a 15-min pre-warmed cache).

## Deployables (one binary, 4 namespaces; legacy Java `offers-supplier*` deployables still exist for old flows)
| Deployable | consumers | Role |
|---|---|---|
| `supplier-optin-admin` | no | HTTP — internal/admin tools |
| `supplier-optin-panel` | no | HTTP — supplier panel BFF (`/v2/supplier/*`, `/v1/discount-submission/*`, debug routes observed here in prd) |
| `supplier-optin-consumer` | yes | Kafka: opt-in / discount events |
| `supplier-optin-worker` | yes | Kafka: work-unit fan-out (ES write + offer creation/deletion) |

## Flows (sync entry + async fan-out, reconciled by the state machine)
- **Opt-in lifecycle**: `POST /v2/opt-ins/create`, `PUT /v2/opt-ins/update` (files via GCS), `GET /v2/supplier/optin/:optin_id`,
  `/v2/supplier/optins/:event_id`, `/v2/supplier/optin/:optin_id/eligibility`; async opt-in processing consumer.
- **Discount submission**: `POST/DELETE /v1/discount-submission/{batch,bulk,sync}` → tasks + work units → work-unit consumer
  → `offerservice` (offer-platform-go create/delete) + ES enrichment. Raw submitted discounts live in Scylla
  `supplier_event_product_discounts_v2` (input discounts, TTL `scylla.offer_ttl_secs`); PDR rows = product discount recommendations.
- **Price change**: `pricing.price_change` consumer re-evaluates discounts (BRP/PRP ceilings) → offer delete/recreate.
- **Price drop (PD)**: ingested from `sp_price_drop_automation` (mqId 5660), stored under the `PRICE_DROP` program, stacks additively.
- **Enrichment**: product-details + supplier-product enrichment consumers; `/v1/product-enrichment/{optin-view,event-view,transfer-price}`.
- **Deal offers / sale insight / sale offer recreate / WDRP removal** domain packages exist (see init.go imports).

## State machine (MySQL `optin_db`)
`tasks` (status PENDING → PLANNING → PLAN_READY → PUBLISHED → IN_PROGRESS → COMPLETED | FAILED; `flow_identifier` on root
tasks = `FlowIdentifierForOptIn(optInId)` or `FlowIdentifierForDiscountSubmission(optInId, supplierId)`),
`task_progression_rules` (DAG: completing task A triggers task B), `work_units` (task COMPLETED only when
completed_work_unit_count == total_work_unit_count). Transitions go through `UpdateTaskStatusIfNonTerminal`; TC events on mQ 3779
(`tc-topic`). A task stuck IN_PROGRESS with work units not completing ⇒ look at the worker consumer (lag, errors) and the
downstream it calls (offer-platform create, ES).
Consumer errors are classified retryable vs non-retryable; bare errors retry until DLQ — a consumer "stuck" on one message is
usually a non-retryable payload being retried.

## Storage / infra
MySQL `optin_db` (tasks, work units, opt-in entities, filter labels) · Scylla (input discounts v2, PDR; Prism CDC from
`supplier_event_product_discounts_v2`) · mSearch/ES (supplier-product docs: enrolled/valid products per opt-in) · Kafka via mQ
(14+ producers/consumers; `mq.consumer_enabled` per deployable) · GCS (opt-in files) · ZooKeeper (`bootstrap.*` flags, e.g.
`bootstrap.replace_optin_ids`, `bootstrap.enable_taxonomy_catalog_enrichment`) · freecache (event-service responses, filter labels).

## Downstreams
offer-platform-go (`offerservice`) · supplier-payment (transfer prices; primary + fallback host) · product-amplifyr (PAMP:
BRP/PRP via BASIC_PRICE / PREMIUM_PRICE; primary + fallback) · taxonomy (catalog enrichment, flag-gated) ·
meesho-event-service-go (programs/events, cached 15 min) · semantic-search-manager (mSearch).

## Debug tools (`mcp__optin__*`, GET only; prd host supplier-optin-panel)
`optin_task(task_id[, work_units=true])` · `optin_input_discounts(supplier_id, event_id, product_ids)` (event id, not opt-in id;
`product_discount_inputs: {}` = nothing submitted) · `optin_pdr_recommendations(supplier_id, product_ids)` ·
`optin_enrichment(optin_id, supplier_id[, view_type])` (404 = opt-in not found) ·
`optin_supplier_products(supplier_id|optin_id[, program_id, exclude_program_id, valid, size, cursor])` ·
`optin_supplier_product_count(supplier_id, optin_id[, program_id])` · `optin_eligible_vs_participated(supplier_id, program_id[, optin_id])` ·
`optin_supplier_product_aggregate(fields, supplier_id|optin_id)`.
Playbook "supplier S's discount for product P in opt-in O isn't live": `optin_input_discounts(S,P,O)` (did the submission land?
values vs BRP/PRP) → `optin_supplier_products(S,O)` (is the product enrolled/valid in ES?) → task/work-unit status for the
submission (`optin_task`) → then offer side: `product_supplier_offers(P,S,currentvalid)` / `offer_details`. The first hop that
disagrees names the owner: optin (submission/task), worker (lag/errors), offer-platform (mapping/filters), pAmp (price ceilings).

## Glossary
BRP/PRP = basic / premium return price (pAmp BASIC_PRICE / PREMIUM_PRICE; discounted BRP must stay below discounted PRP) ·
TC = task coordinator (mQ 3779) · WU = work unit · PDR = product discount recommendation · PAMP = product-amplifyr ·
PSM = product supplier map · SSCAT = sub-sub-category · WDRP = wrong/defective retail price · BASE/FLASH/FGO/ATC = program types
(FLASH nests under BASE; FGO uses INPUT_INTERVAL mode) · PD = price drop · CAC = config-as-code.
