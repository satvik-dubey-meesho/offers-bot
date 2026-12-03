# offer-platform-go — what on-call must know (from the repo's CLAUDE.md + docs/architecture.md, Oct 2026)

**Purpose:** offer storage + retrieval. Owns user / audience / product-supplier / SSCAT offer mappings, applies
eligibility filters, serves them on the hot read path (gRPC `FetchUserOffersV3`, ~70–110k rps) and over HTTP for a
few clients. Does NOT own ranking, AB, taxonomy or event data. Scylla is the source of truth for offers; MySQL only
for offer-upload jobs.

## Deployables (one binary, 5 namespaces)
| Deployable | Role | consumers |
|---|---|---|
| `offer-platform` | gRPC serving (main traffic) | no |
| `offer-platform-ranking` | gRPC for ranking flows | no |
| `offer-platform-cart` | gRPC for cart-context offers (redemption counts) | no |
| `offer-platform-go-http` | HTTP: `/v2/offer/*` create/disable/edit, `/v1/sscat/*`, `/debug/code/*`, `/admin/*`, MeeUPP webhook | historically yes |
| `offer-platform-go-consumer` | the ONLY namespace meant to run Kafka consumers | yes |
Invariant: consumers on more than one deployable ⇒ duplicate partition assignment ⇒ duplicate offer create/disable processing.

## Read path `FetchUserOffersV3` (stages — where a symptom lives)
Top-level kill switch `KillSwitch.DisableOfferFetch` ⇒ empty success response (looks like "no offers for anyone").
1. **Six parallel branches** (each kill-switched): redemption counts (Scylla `global_user_offer_redemption`, cart only) ·
   audience ids via **AB service** (`ab.prd.mrouter.int`, 35 ms timeout, optional → `context deadline exceeded` to AB is
   graceful degradation, anon users get `AllUserAudienceID=14`) → audience-offer map (freecache → mCache 103) ·
   **product-supplier ids** (mCache 30 → Scylla `product_offers`) · user-product-supplier ids (logged-in only) ·
   AB experiments · NDP upcoming members (Redis zset `NDP_FUTURE:<pid>_<sid>`).
   Branches 1–4 fail the request; 5–6 only log/metric.
2. **Offer details batch**: `offerdetails.MultiGet` (mCache 32 → Scylla `offers`) + base offer details (freecache → Scylla `base_offer_details`).
3. **Missing events**: event cache (in-memory, refreshed every 6 h) → sync fetch from offers-event-service(-go), 50 ms timeout.
4. **Time-slot bucketing + filters** per slot, early exit: status ACTIVE → audience (incl. blacklist) → context tag →
   client type → redemption limit → custom (`filterFirst01BRPOffer`). Each rejection bumps `offer_filter_by_<reason>_count`.
5. Response `productOffers[productId][sid][supplierId]{default, variations}` + `user.{offers, upcomingOffers}`.
So: an offer that exists but is not served was dropped at a stage: not mapped (POM/user map), not fetched (cache/DB miss,
event missing), or filtered (status, audience, tag, client, redemption, timeslot). Use the debug tools to find the stage.

## Write path (create / disable / edit)
One core (`offercreate.Service.CreateOffers`, `offerdisable`, `offeredit`), many adapters:
HTTP `POST /v2/offer/create|disable|edit|disable/events` (client-id auth) · Kafka `offer_create_disable_request` (mQ 1841, JSON) ·
`meeup_offers_avro_test` (mQ 2843, Avro, table-upload path from MeeUPP/Airflow) · `offer_for_products_upload_job_topic` (mQ 1328).
DLTs: `offer_create_disable_request_dlt` (1842), `offer_create_from_upload_job_meeupp_dlt` (3337), `offer_for_products_upload_job_dlt_topic` (1329).
Create = validate (timeslot inside event window, discounts, funding) → idempotency pre-check (mCache 103) → `base_offer_details`
(Murmur3 id) + `offers` row → construct mapping (`product_offers` batch write, Prism event, indexing event mQ 2318). Scylla TTL =
event end − now + `ScyllaWrite.TtlBufferSeconds` (the 15-day buffer that makes date remapping possible).
Schema versions: 1 Java-era (read only), 2 Go old (phasing out), 3 Go new (all writes). Both maps live on `OfferMapping`.

## Storage / caches
Scylla keyspace `offerplatform`, cluster `scyl-dmnd-offer-offrnew`: `offers`, `base_offer_details`, `product_offers` (POM),
`user_product_supplier_offers`, `sscat_offers`, `global_user_offer_redemption`; read/write timeout 50 ms.
mCache ids: **30** `product_offer_map` (POM + user-product-supplier + NDP, context-guarded 30 ms), **32** `offer_details`,
**103** `audience_offer_map` (+ upload-job idempotency). freecache: audience map 10 MB, base offer details 100 MB, sscat 5 MB.
MySQL `offer_platform`: upload-job state only (`KillSwitch.DisableOfferUploadJobSQLDB`).

## Downstreams (all time-budgeted, best effort)
AB `ab.prd.mrouter.int` 35 ms · event-service `offers-event-service(-go).prd.meesho.int` 50 ms, 3 retries · taxonomy
`taxonomy-new.prd.meesho.int` 3 s (write path only) · meeupp-airflow `model-airflow.prd.meesho.int` 5 s.
"context deadline exceeded" to AB / mCache in logs is expected at Meesho scale; judge by share and by whether gRPC
callers still get OK.

## Dynamic config (ZK, polled every 5 min; `zk_config()` tool shows the live snapshot)
`KillSwitch.*` (DisableOfferFetch, DisableUserAudienceOfferFetch, DisableProductSupplierOfferFetch, DisableNdp,
DisableCompositeOfferIdEncoding, DisableOfferUploadJobSQLDB, …), `MCache.<name>.Enable*ContextGuard`,
`ProductSupplierOffers.DataFetch.{Return,Fetch}OldSchemaData`, `event.modifiedOfferReadSlots` (sale-date remapping — see
offer-read-flow.md), `cloudProfiler.enabled`. A flipped kill switch explains "everything disappeared without a deploy".

## Glossary
POM = product offer map (`product_offers`) · BOD = base offer details · NDP = New Deals Program (upcoming offers, Redis zsets) ·
FGO = Flexi Growth Offers · MEEUPP = upload-job pipeline (Airflow) · DLT = dead-letter topic · composite offer id =
proto-packed (productId, supplierId, offerId), new schema only.
