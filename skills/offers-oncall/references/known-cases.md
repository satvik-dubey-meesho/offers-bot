# Known cases — what #offers-product-tech asked and how the on-call resolved it

Mined from the channel: Part 1 = 28 Sep → 28 Oct 2026 (33 threads), Part 2 = 1 Aug → 27 Sep 2026 (109 threads), Part 3 =
1 Jun → 31 Jul 2026 (376 threads). Use it like Feedie's runbooks KB: a large share of questions match a known shape. Match on the
shape, run the case's checks with today's ids, then reuse the by-design wording or the manual action. Always cite the case
date so the reader can open the thread. The scripts, re-triggers, curls and re-uploads named here were run by humans —
the bot never runs them; it names the action and the owner to tag. Note the **old supplier panel was closed on 25 Sep
2026**: "snapshot re-trigger" cases (Part 2 A1/B1) are historical; a new report with that shape means the seller is not in
the migrated cohort. Full extracts with permalinks: `docs/channel-cases/*.md` in the repo (not shipped to the bot).

# Part 0 — live incidents the bot was tested on (Dec 2026)

## E. Serving failures caused by event data

**E1. Event disabled after offers were mapped → serving 5xx** (3 Dec 2026, event 1020 "Jan-Feb-Mar: 16 Days") — timeline from
`#event-update-channel`: event created 16:41 IST (amar.g) → programs BASE 100050 (16:43) and FLASH 100051 (16:58) added →
offers created/mapped for it → program BASE disabled 17:40 and the EVENT disabled 17:55 IST (om.maind, test reasons) →
from ~17:58 `offer_remap_outcome_count_value{outcome="event_not_found_in_cache", event_id="1020"}` goes non-zero on
prd-offer-platform and prd-offer-platform-ranking → `applyModifiedTimeSlotRemap` (offer-platform-go
`productsupplier/entity_mapper.go`, commit 19bf56e) treats the unresolved event as a fatal mapping error → logs
"modified slot remap could not resolve every event" + "Error fetching offer ids" → FetchUserOffersV3 / FetchOfferIds return
gRPC Internal (13), ~1/s on 40–100k rps → GRPC_5XX_Alert_Contour_GKE pages at 18:35, 18:50 (offer-platform), 19:14, 19:26
(ranking), assigned Saket Sarraf. The event API omits missing/invalid ids from HTTP-200 responses, so event-service health
looks fine. Fix: offer-platform-go PR #1560 (remap skips disabled events, merged 19:50 IST) — until deployed, disable /
unmap the offers that reference the event (BizOps disable upload); do not flip `event.dateRemapping.enabled` (it changes
sale schedules). What the bot must say: who disabled what when, remaps failing per second and since when, the RPC that
fails for callers, affected example pid/sid from the logs, the fix and whether the serving build has it. Checks:
`event_snapshot(1020)` → `remap_failures("offer-platform")` → `kibana_errors(deployable="offer-platform", query='"could not
resolve every event"')` → `pom_snapshot(pid, sid)` for one affected pair → `#offers-infra-alerts` threads →
`ringmaster_list_service_deployments("offer-platform-go")`.

## F. Nov–Dec 2026 threads (held-out eval set — the bot scored 4.3/10 before these rules)

**F1. "Only one product / catalog eligible for Winter Mela"** (2 Dec SID 34046; 3 Dec SID 1961673) — by design: the Winter
Mela opt-in is a LEADLIST opt-in opened for specific products; only those are eligible, whatever else the supplier sells.
Check `optin_eligible_vs_participated` (eligible 1 of many); answer in one line; Saket Sarraf resolved both. Do not
contradict the supplier with a bigger eligible count from another program.

**F2. "DD (Daily Deals) sunset on 1 Dec but orders still show DD offers"** (3 Dec, events 573 main / 571 extended, opt-ins
475–478) — humans' path: get the offer ids from the affected orders; the last DD offers ended 2026-11-30 23:59:59 IST
(silver offers table) and the per-event redemption metric drops to 0 at 1 Dec 00:00. Bot path: `event_serving(573)` /
`(571)` over 1–2 Dec; if no redemptions → UNRESOLVED, ask for the order offer ids. Config state is not serving proof.

**F3. Mall BAU table 336,507 rows stuck at 99 %** (28 Nov; again 30 Nov 317,411 rows) — ~2.2k rows (≈0.5 %) failed on a
cache error, the rest were created, so the bar never reaches 100 %. Action: reconcile against gold.offers_master_updated
(BizOps found 9 missing rows), re-upload only those under a new table name; fix in progress (Bhavya Boda, Saket Sarraf).

**F4. VOS "Please resolve validation errors before submitting", no errors shown** (26 Nov SID 5146081) — the flash
discounts were fine; the BASE sale had WDRP discount 0 %, so WDRP after discount (₹140 / ₹240) was not below the Meesho
price after 15 % (₹127 / ₹212): rule `floor(BRP·(100−wdrp%)/100) < floor(PRP·(100−meesho%)/100)` per product
(supplier-optin-go `discounted_price_validation.go:71`). Fix: raise the WDRP discount in base until it is below, then add the
products to flash again (Bhavya Boda).

**F5. "Error in file uploading" with no backend and no frontend logs** (4 Nov SID 805569) — no attempt reached
supplier-optin-panel or supplier-platform-web in the window; ask the supplier for the time / a retry (Aniket, Sandesh).

**F6. "Which experiment gives a BRP order the premium return experience"** (16 Nov, user 22847906, ZERO_ONE_BRP offer
7c7cbdc0-…) — nothing in offers checks "first order"; applicability depends only on the offer's audience; the offer's
creator (Pranjal Gautam) owns the audience definition — route, do not guess (Thomas Rahul).

# Part 1 — 28 Sep → 28 Oct 2026

## A. Seller panel errors (supplier-optin) — the most frequent class

**A1. "Something went wrong" on Base / Flash / Additional opt-in** (28 Sep SID 3683068 · 29 Sep SID 1308261 · 2 Oct
SID 2928556 · 3 Oct SID 1624859) — by design, a price validation: *price after discount for BRP must be strictly lower
than price after discount for PRP/WDRP*. "BRP:87 PRP:88" style equality fails. Check: `optin_input_discounts(supplier_id,
event_id, product_ids)` for the submitted percentages and the enrichment view for the two price tiers. Answer: the seller
must change the discount so discounted BRP < discounted PRP; it is not a bug. Flash-specific: if the error persists,
remove the products from Base opt-in and re-add the base discount (Gaurav, 29 Sep).

**A2. WDRP shows in Additional but not in Base / incremental discount fails** (4 Oct SIDs 714020, 2505191) — the panel
does not allow different BRP and PRP discounts here; the seller is often in the product-insight / competitor-insight
experiment. Action: seller re-submits Base opt-in (select all products, submit again); it refreshes the WDRP/PRP state
the Additional tool reads. Then Additional works.

**A3. Bulk discount "WDRP error" in the Base 21-days panel** (5 Oct SIDs 2686504, 159758, 1162829, 40609) — expected:
a uniform bulk discount violates PRP > WDRP for those PIDs; they need an individual discount. Not a panel bug (Garima).

**A4. Base opted out but Additional still shows opted in** (4 Oct SID 20770) — by design: Base opt-out does not cascade;
the seller removes the products from the participated list in the Additional Discount Tool separately.

**A5. Catalogs missing from the "Limited window: opt-in open for first 3 days" list** (29 Sep SIDs 3483270, 32726) —
eligibility data: either the catalog is **invalid on the taxonomy side** (what Marvel uses for validity) or the product's
ES document is missing `valid` / `oos_override` keys (catalog update events never arrived). Check
`optin_supplier_products(supplier_id, valid=…)` and `optin_supplier_product_count`; the fix is on the eligibility data,
not the panel. Owners: Gaurav (panel), Abhishek Arora (biz eligibility data).

**A6. Mega Offer participation "not visible" on the panel** (16 Oct SID 4284264) — verify from opt-in data which month
and how many products are enrolled (`optin_supplier_products` with the Mega Offer opt-in id); opt-in API failures are
traceable only in Prism user-audit logs (request + status code), not client events.

**A7. Whole supplier panel not loading** (7 Oct) — supplier-panel FE on-call (Rajendra Choudhary), not offers.

**A8. Supplier opt-in posts with only the "Supplier Opt-in Issue tracker" bot reply** have not been looked at by a human
yet; ask for the error text, the SID and the BRP/PRP prices.

## B. Offer not visible / not served

**B1. "Active in debug tool but not on the app" at sale start** (9 Oct 14 PIDs · 23 Oct Honasa SIDs 2883268, 1859281…)
— by design: the **sale cache warm-up** ran (12 PM on sale eve for MDS; "afternoon" for MBS); any offer created or
re-created after it (including a revised discount re-uploaded after a disable file) is not served in the first hour
(12–1 AM) and shows after the cache clears at ~2–3 AM. Check offer `created_at` vs the warm-up time
(`product_supplier_offers(pid, sid, tier=db)`), then say "QC in the morning". Do not escalate.

**B2. Mall flash offers missing from the Flash Sale widget / CLP** (23 Oct event 576, PID 498232777 and ~4k catalogs)
— if `product_supplier_offers` / `currentvalid` shows the flash offer on the PID, the gap is **catalog → widget-collection
tagging** (widget/CLP team: Jugal Oommen Shibu, Janki Mandlekar, Sumit Roy Majumder), not offers. Also: the flash widget
only renders in its slots (12–1 AM, then 9 AM). Flash CLPs have no discount filter, so a flash opt-out mid-sale needs
de-tagging — BizOps policy was "no flash opt-outs this sale".

**B3. Scrap-table offers "uploaded successfully" but absent from gold.offers_master_updated / debug tool** (7 Oct event
470) — the upload job is async; "success" only means the file was accepted. Cause was offer end time (7 Jan 2027) after
the event end (31 Dec 2026) → consumer error `no_timeslots_in_event_window`. Check `events(mode=byid)` window vs the
offer slots, then the consumer ERROR patterns for that string. Fix: extend the event end, re-upload under a **new table
name**. Side check Rohit raised: offers on audience 14 that are MEESHO-funded with no redemption count.

**B4. Web vs app show different discount % for one PID** (23 Oct PID 439965288 / SID 774928) — by design: the offer is
the same (48%); the % differs because price computation differs per platform. Verify the single offer with
`product_supplier_offers` (the admin debug tool `admin.meeshosupply.com/v3/promotions/debug?currentTab=getOfferList&
supplierId=<sid>&productId=<pid>` reads the same) or gold.offers_master_updated.

## C. Wrong / multiple offer served

**C1. Deleted flash discount but the old offer id is still served; `offer_id_update` has two offer ids** (29 Sep supplier
2664410) — known **orphan/duplicate-offer bug**: the opt-in consumer was disabled over the weekend, so a re-add created a
new offer id and the delete hit the other. Orphans are disabled manually until the fix ships (Gaurav; ETA owner Narayan
Soni). Check: `product_supplier_offers tier=db` lists both; the deleted one must be DISABLED.

**C2. FOD offers on overlapping audiences — cart offer flips between 50% and 40%** (28 Oct audiences 170412, 170558) —
serving should pick the highest, but when the flip starts exactly when new offers went live, disable the older/duplicate
offers first (it mitigated), debug afterwards. Check `audience_offers(mode=offerids, ids=…)` and
`audience_offers(mode=active, …)` for both ids; name the older offer as the disable candidate.

**C3. "37% applied without consent, seller only gave 9%"** (11 Oct SID 260620) — the seller's **own Additional-discount**
entry for the first 2 days (25%) stacked on base: BASE 9% + AD 25% ≈ 34–38% effective. Check `optin_input_discounts(sid,
1007, pids)` for the `AD_BASE` / `AD_FLASH` program entries before saying anyone else applied it. Reading the evidence:
an offer with `created_by: supplierID_<sid>` and client `20032` (the supplier panel) **is the seller's own submission**,
even when the amount equals the panel's PDR recommendation — accepting a recommended value in the panel is still the
seller submitting it. Say "the seller submitted 25% additional in the panel on <created_at>", not "the system enrolled
them". Opt-out → SX. Opt-out requests go to SX, and SX honours them only when the
applied discount is **discrepant** with what the seller set, never for a seller's own mistake (9 Oct SID 2074573).

## D. Pricing questions that are not offers questions

**D1. App SP differs from the SP in a query / sheet** (9 Oct Ajanta PID 361796688, Layasa 488177749) — pricing team,
not offers: price = IP − supplier discount + shipping (COD price), then − prepaid discount = UPI price; compare in the
same zone (zone D for pincode 485331). Say "offer is X%, the rest is pricing" and route to pricing (Bhavya Jain, Ritik
Jain, Dileep Kumar Nagudasari).

**D2. Same discount on two days but price up by ₹10** (10 Oct Mamaearth) — prove the offer did not change by comparing
`supplier_discounted_price` / supplier-offer on the actual order ids; day-to-day differences are pincode and user-level
offers.

## E. Process and infra rules stated by the on-call

- **Scrap uploads**: one running thread per sale; naming `scrap.sale_<user>_FALSE_<date>_<time>` (create),
  `scrap.discount_removal_<user>_…` (disable), `scrap.flash_<user>_TRUE_…`, `scrap.bau_<user>_TRUE_…`; supplier opt-out
  tables (`scrap.<sale>_optout_sid_<sid>`) are **not** mall tables — they are processed against opt-out event **1007**.
  MDS mall events: Base **575**, Flash **576**; MBS mall **569**.
- **Quantum limits**: ~10k rows/hour; during the sale daily changes have a 24 h TAT and max 2K rows (revisions = disable
  then re-upload); BAU 2–3k/day fine; same-day/late uploads need Anand Jain + Karthik K approval; share total quantum ahead
  so infra and the SOS team (DB not scaled for the sale) can plan. Everything must land before the pre-sale indexing /
  cache job or it misses the first slot ("complete all uploads by 4").
- **Manual SID×PID disable**: BizOps shares a scrap table of pairs; on-call (Hiran S V) processes it against event 1007;
  check the upload thread first — the same table may already be done (10 Oct SID 4718604).
- **Pre-caching / QC**: QC before the warm-up, but one QC layer per construct is enough to start; Daily Deal offers are
  modified at runtime so QC them from served samples / the MBS offer dashboard, not silver tables (21 Oct).
- **Sale-event offers carry no context tags** → visible on every RE for every user when they are the best offer; the
  MBS offer dashboard hits serving with a future timestamp per hour slot, so its counts are exactly what will be served.
- **offer_change_events** (ns prd-supply-backend-shared-1): sale offers are mostly created at opt-in time (opt-in opens
  months before); spikes come from bulk Mall uploads and opt-in close — share quantum with the SOS/consumer team.
- **Event expiry**: "ends 31 Oct 00:00" = end of 30 Oct; owner = creator unless reassigned; extend before expiry or
  uploads fail with `no_timeslots_in_event_window`.
- **gRPC client onboarding (user offers API)**: copy Cart — SDK `com.meesho.offerplatform:offers-client` (cart on 1.73.96),
  `OfferPlatformUnifiedService.fetchUserOffers(...)` with the contextTag (e.g. `MEESHO_BNPL`), `client.op-grpc` block
  from cart's application-prd.yml, 100 ms deadline in prd, own clientId/clientToken from the offers platform team (Om Maind).

## Who answers what (Oct 2026)

Gaurav . — panel / opt-in / WDRP validation · Atul Parthasarathy — serving, cache, platform behaviour · Garima Khatri —
cache warm-up, WDRP · Satvik Dubey — uploads, catalog validity, infra quantum · Vivek Sharma — visibility, process ·
Rohit Ranjan — event config, upload consumer errors · Om Maind — pre-caching, API onboarding · Hiran S V — manual
disables · Ravi Teja G — biz QC, opt-in data · Abhishek Arora — biz eligibility data · pricing → Bhavya Jain / Ritik Jain
· widget & tagging → Jugal Oommen Shibu / Janki Mandlekar · supplier-panel FE → Rajendra Choudhary · opt-outs → SX
(Vishnu Vardhan).

# Part 2 — 1 Aug → 27 Sep 2026 (109 threads)

## A. Seller panel errors (supplier-optin)
**A1. "Something went wrong" when opting in / participating (old panel)** (1 Aug 20+ SIDs; 8 Aug tracker thread 135 replies, 240–300 tickets on hold; 10 Aug SID 2390; 24 Aug SID 4603688; 25 Aug SID 121626; 9 Sep SID 4591618; 10 Sep SID 167905) — manual action: old-panel opt-in snapshot is stale; on-call re-runs the snapshot re-trigger script per SID + event id. Check: the "Supplier Opt-in Issue tracker" sheet/CSV (SID, sale name, event id from the events sheet); a sale with no opt-in created cannot be fixed this way. Action: "have re triggered snapshot for all those sid's, will be resolved in some time"; bulk lists are handled from a CSV. Owner: Satvik Dubey, Gaurav ., Aniket Maitra, Saket Sarraf, Bhavya Boda, Garima Khatri (rotation).
**A2. Old panel vs new panel migration** (8 Aug: new flow at 70% of traffic; Sep: new panel scaled to all non-opted-in sellers with >1000 products, 100% of non-opted-in by 19 Sep; 25 Sep: migration of opted-in sellers started after old-panel opt-in closed, ~2 days, old panel tool closed, QC on Monday 28 Sep then new panel opened) — by design: A1/B1 snapshot issues exist only on the old panel ("When the migration will be done to new panel this would be resolved", Satvik; "This is a issue only on old-panel", Niku Raj 23 Sep). Check: after the rollout, an old-panel-style failure means the seller is not in the migrated cohort (17 Sep SID 813293). Action: re-trigger snapshot now; ask Bhavya Chandrasala/Abhishek Arora to check cohort membership. Owner: Abhishek Arora (PM), Ravi Teja G (QC/comms).
**A3. "Something went wrong while adding products" (new panel, MBS)** (13 Aug SID 225629; 6 Aug SID 21993; 7 Aug SID 417387) — bug/data issue: `v2/discount-submission/batch` fails when a product is submitted without BRP discount while a BRP (WDRP) price exists, or WDRP equals premium price; FE builds the request from the product-enrichment response (prices from product-amplifyr). Check: Kibana logs for the batch call; replay payload in pre-prod. Action: ask supplier to retry on web browser (21993); check the pending download completed (417387); 225629 escalated to product-amplifyr as transient. Owner: Gaurav . (backend), Sandesh Prakashrao Dudhabaware (FE).
**A4. "price validation failed WDRP" / PRP vs BRP condition** (14 Aug SID 4211430; 21 Aug SIDs 1931355, 2569480, 2406518, 1851570; 27 Aug SIDs 2482139, 1422485; 2 Sep SID 815958; 3 Sep SID 9660; 22 Sep SID 1669847) — by design: PRP (Meesho) price after discount must be strictly greater than BRP/WDRP price after discount; equal fails. The panel prints the failing condition bottom-right with the PID. Check: Kibana namespace `prd-supplier-optin-panel` AND "<SID>" → `ProcessSync: final price order invalid error="price validation failed: WDRP price after discount (74.00) must be less than Meesho price after discount (69.00) for product 1026626477"`; FE sees HTTP 400 from `/discount-submission/batch`. Action: supplier raises the discount % or corrects WDRP price; no backend action. SID 9660 (5% base with 6/7/8% WDRP still failing) stayed unresolved; KT to KAMs proposed by Abhishek Arora. Owner: Gaurav ., Vivek Sharma, Satvik Dubey.
**A5. "There are some issues with your uploaded file" / discounts not set** (11 Aug SID 2483774; 14 Aug SID 878144; 18 Aug SID 3160190; 21 Aug SIDs 14746, 1255698; 31 Aug SID 1840222; 4 Sep SID 2364; 7 Sep SID 3705829; 23 Sep SID 706965) — by design: empty discount columns, an old template with invalid products, or no base discount (flash needs base) are rejected; the panel generates an error excel with the bad rows. Check: on-call opens the uploaded file / upload history. Action: supplier downloads the "file with issues", fixes, downloads a fresh template and re-uploads; "no backend help is required for these issues" (Satvik). Owner: Aniket Maitra, Garima Khatri, Vivek Sharma, Saket Sarraf.
**A6. File download / upload / "Validating products" stuck** (19 Aug SID 14746; 20 Aug SID 1838016; 21 Aug SIDs 226200, 3160190; 18 Aug and 16 Sep SID 3705829; 19 Aug SID 16210; 20 Aug SID 1968538; 24 Aug SID 50914; 28 Aug SID 711 validating 2 days; 3 Sep SID 3857870 unanswered; 17 Sep SID 813293) — manual action: the supplier's download/validation/upload job is stuck; on-call completes or re-triggers it ("download is completed", "This file has been processed", "I have triggered fresh download"). 25 Sep SIDs 701255/701307: consumer lag on Kafka topic `sp_file_processing_lvl2_topic` (supply-backend-shared-1); configs tweaked; files queued before the opt-in deadline are still processed after it. Check: supplier's job status; Kafka Grafana lag for the topic. Owner: Aniket Maitra, Bhavya Boda, Satvik Dubey.
**A7. Supplier with more products than the excel limit** (14 Aug SID 878144, 11 lakh products) — by design (limitation): no excel can be generated; mostly unresolved in thread; escalate to Abhishek Arora. Owner: Gaurav .
**A8. Download/Upload button inactive when support views the panel** (21 Sep SID 3981779) — by design: SSO (internal) login is not authorised for those buttons; supplier side was fine. Action: verify from the supplier's own login. Owner: Satvik Dubey.
**A9. Burst of participation errors in one afternoon** (18 Aug SIDs 167905, 1237755, 1691149, 810304, 1461368) — bug (transient incident): "ask the suppliers to try again"; resolved same day. Owner: Aniket Maitra.
**A10. Report without sale / opt-in id** (3 Aug SIDs 478977, 1837941) — unresolved: on-call asked "which sale optin"; nothing else possible. Rule: every report needs SID + event/opt-in id, filed via the Supplier Opt-in Issue tracker workflow (Garima, 1 Sep SID 24661).
**A11. No upload attempt / no eligible products at all** (18 Aug SID 401582 "supplier has not tried to upload file"; 10 Sep SID 156152 "all product valid : false") — by design: check upload history and product validity flags first. Owner: Aniket Maitra, Saket Sarraf.

## B. Offer not visible / not served
**B1. No products / zero eligible / catalog in neither Participated nor Non-Participated (old panel)** (14 Aug SIDs 12612, 4589829, 4631486; 21 Aug SID 4605829; 25 Aug SID 484772 and 28 SIDs incl. 4558952, 4510458; 27 Aug SIDs 65360, 1159517, 1804646; 1 Sep SID 24661; 23 Sep SID 399486 base 4230 vs flash 88; 25 Sep SID 4638648 70 inventory vs 13) — manual action: snapshot re-trigger ("This should be resolved"); for partial visibility share the missing PIDs so product-level eligibility can be checked; after a flash fix the supplier must opt in again. Owner: Bhavya Boda, Aniket Maitra, Garima Khatri, Niku Raj, Satvik Dubey.
**B2. "NO UPCOMING SALE EVENT" / no PIDs for many new-panel suppliers at once** (12 Sep and 17 Sep, sample SID 663080) — bug/capacity: the Elasticsearch cluster behind the supplier panel (msearch) was latent under load. Check: ES latency alerts; panel error rate. Action: ES scaled vertically, fetch size cut 1000→500, banner globalization experiment paused (highest RPS); structural fix owned by msearch. Owner: Ritwik Jain, Rohit Ranjan, Saket Sarraf.
**B3. "Is the offer live on these PIDs?"** (8 Aug PIDs 530295316, 557008736, 974858146, 984998768, 985028594) — by design: needs PID + supplier_id; verified in the offers admin panel. Owner: Garima Khatri.
**B4. Top-selling PIDs lost their discount after a consent-table disable** (16 Aug SID 29812, PIDs 593372428, 381590499, 642298383) — data issue: an old-panel supplier was wrongly in the deals consent-removal table and all its offers were disabled. Check: debug tool. Action: analytics re-fetched tool + review-panel offers and offer-ops re-uploaded `scrap.aug_rs_base_review_panel` / `scrap.aug_rs_base_tool_data` (event 526) and `scrap.aug_rs_flash_review_panel` / `scrap.aug_rs_flash_tool_data` (event 527). Rule: confirm panel type before disabling from a consent table. Owner: Abhishika Gurung (PM), Parkavi Chidambaranathan, Garima Khatri.
**B5. Old-panel tool missing from Upcoming/Live tabs; Check and Fix shows 60 of 2177; Review Discount month unclear** (21 Sep SID 2606874; 12 Aug SID 1129558; 22 Sep SID 4234826) — mostly unresolved in thread; escalate to Abhishek Arora / Pratham Naik (new-panel tabs). For review deals: the panel shows the last synced month; October deals were not synced on 22 Sep (Garima).

## C. Wrong / multiple offer served
**C1. Final Base Discount live with no base/deals source — 0.84 OC escalation** (19 Sep, event 1007 MBS, new panel) — bug: `create_offer` and `delete_offer` were processed out of order for ~3500 offers (~600 suppliers): the delete ran first as a no-op (offer id not yet created), then the create produced an unexpected offer (Ritwik Jain MoM). Sizing: of the 0.84 OC, 0.62 OC were legitimate new-panel deals opt-ins, ~0.18 OC were 5% discounts whose delete carried no offer_id; true mismatch 0.011 OC base + 0.012 OC flash; silver-vs-gold comparison found ~2.5k cases. Check: debug tool for offer ids; `silver.msg_growth__supplier_event_product_discounts_cdc` (supplier actions) vs gold offers table (served); scraps `scrap.base_discount_mismatch_check`, `scrap.flash_discount_mismatch_check`, `scrap.sept_miss_sale_discount_journey`. Action: script deleted the identified offers ("reconciled, now they are matching with what the supplier gave", Gaurav); short-term fix retries delete when offer id is absent; structural queue sync planned for MBS code freeze; all uploads frozen while the P0 was open. Owner: Ritwik Jain, Gaurav ., Vivek Sharma, Bhavya Chandrasala.
**C2. Silver shows opt-out but discount still served/visible** (23 Sep, event 1007) — bug: opt-out/delete consumers were disabled during the sale day, so deletes were not applied; fix in progress. Check: CDC `mutation_type='delete'` for program_id 100011 (base) / 100012 (flash) vs `silver.msg_offer_platform__offer_platform_offer` status DISABLED with disabled_reason `price_increase` / `discount_deletion`; scrap `scrap.supplier_optout_mbs_sid_pid_offer_id`. Action: reconcile after the sale and disable leftovers. Owner: Gaurav .
**C3. Price far lower than the uploaded discount** (16 Aug PID 869906515, 30% uploaded, price Rs 3) — by design: best Meesho-funded offer + best supplier-funded offer stack (here the uploaded 30% is the MEESHO-funded offer; the supplier-funded Regional Sale offer is 24%; plus regional 24%), and a 69% `MALL_VRS` discount came from pricing, not offers. Check: admin/debug for the PID plus user id. Owner: Atul Parthasarathy.
**C4. BI shows several flash discounts for one PID** (20 Aug supplier 208075: order_master_bi shows 40/41/28 vs tool 24%) — unresolved: admin showed only one base offer `46d6835c-2f52-4b00-864d-0f13ee9859d9` (event 1007, 5%) and one Flash Sale Program offer `835bdd83c04a173501561ed005b2cc23` (event 1008, 24%, slots 3–5/5–7/7–9 PM, audience 14). Rule: dump the actual offers on the PID before assuming multiple offers; escalate to analytics. Owner: Aniket Maitra.
**C5. "Users outside the audience redeemed an audience offer"** (27 Aug users 589616527, 588479311, 589225894; audiences 166930, 166931) — by design (requester's check was wrong): they were members. Check: `SELECT * FROM silver.msg_audience__audience_entity_map WHERE year='2026' AND month='08' AND entity_id IN (...) AND audience_id IN (166930,166931) ORDER BY prism_ingested_at DESC`. Owner: Atul Parthasarathy.
**C6. BNPL offer applied intermittently** (3 Aug offer `0842629b-e552-4b95-9465-608d9135f8f4`, stopped Sun until ~3 PM) — unresolved: no historical data; log added; BNPL team asked to alert in real time. Owner: Garima Khatri.
**C7. Flash timer missing on new-panel offers** (2 Aug, 12–1 AM slot) — bug fixed same night; impact ~6.75K orders (flash vs non-flash conversion gap, no flash holdout). Owner: Vivek Sharma.
**C8. MBS base opt-in also enrolls Combo Store base** (22 Sep SID 3180406) — by design: BASE and Combo create the same offer for the same event period; cannot be separated. Owner: Satvik Dubey.

## D. Scrap uploads, FGO, disable tables
**D1. Table "In Progress" at 0%** (6 Aug `scrap.june_bau_discounts_may_ng_20260806_false_miss_2`, 627,236 rows; 5 Aug NDP tables) — manual action: the meeupp upload job failed or pipeline lag; "reupload it once, you can use the same table name" (Garima); 6–7 Aug was a GCP incident, DP team changed the upload-job configs, last table finished by backend script (Atul). Owner: Garima Khatri, Atul Parthasarathy.
**D2. Table stuck mid-way (43–99%)** (10 Aug `scrap.june_bau_discounts_may_ng_20260811_false_miss_2`; 31 Aug `scrap.bau_28aug_disc_pk_sanskriti_bpcbau_30aug_v1/_v3/_v4/_v5`; 31 Aug–6 Sep `scrap.offers_to_be_created_base_sept_fsms_master_v5_1st_final_batch2` → `_remaining_1` (753,704) → `_remaining_2` (353,245) → `_remaining_new3` (256); 5 Sep `scrap.seller_reinvestment_enable_2026_09_05` (1,00,362, event 470) and 12 Sep `_2026_09_12`; 11 Sep `scrap.march_bau_discounts_ng_110926`; 14 Sep `scrap.sale_prakhar_sinha_FALSE_11sep_18_58_13` (662,264) and `scrap.base_review_panel_offer_creation_sept_miss` (3,364,128, event 524)) — recurring known issue, no permanent fix in the period: wait ~30 min for lag, then analytics cuts a "remaining PIDs" table and offer-ops re-uploads it. Check: `LEFT JOIN` the scrap table against `gold.offers_master` to find rows with no offer (Om Maind); or count `silver.msg_offer_platform__offer_platform_offer WHERE event_id='470' AND client_id='10000'` (Garima); verify samples in the debug tool or gold-table queries — the silver table lags. Rules: row_id must be incremental from 1 (Atul); re-uploading already-created PIDs does not double count; on-call renames the backend record so the same table name can be re-uploaded (Atul 5 Aug, Om 31 Aug); concurrency is kept low so one big table (753,704 at 52%) queues everything behind it — never upload big tables back-to-back (Parkavi); slow-but-moving uploads are data-platform capacity, raise with DP (Vivek 26 Aug); table names must have no backticks (5 Aug) and tables built via pyspark may be invisible to the upload tool/Metabase (3 Sep). Owner: Om Maind, Garima Khatri, Atul Parthasarathy, Aniket Maitra; uploads by Parkavi Chidambaranathan / Sai Prajesh (offer-ops); remaining tables by Chethan B R / Bhavya Chandrasala / Sanskriti Gupta.
**D3. Which event id for manual uploads** — by design: manual/table offers use new sale-specific events, never the combined event, because mall discounts differ per sale (Abhishika 24 Aug). Seen: Aug MISS base 544 / flash 545; Aug regional review 526 / 527; Sep FSMS review 524 / 525 and deals 550 / 551; Sep MISS review 524 / 525; MBS+MDS combined panel event 1007; 16 Aug regional panel 1008; seller reinvestment 470 (client_id 10000 = table upload); FOD experiment 508 (valid till Dec); Mall FOD 0-1 Default Event 564 (never reuse: hard check disables add-to-cart); audience id 14 for review/tool offers (regional audience switch is done in serving, Atul 10 Aug). New events are created in the offers admin panel by on-call on request with name, description, category SALE, start/end (11 Sep Priyanshu Gupta). Table-upload steps, event_id column and QC are owned by offer-ops (Sai Prajesh, Parkavi); Meesho-funded experiment uploads need bizfin approval and offer-ops QC before upload (13 Aug Atul; 1.2L rows across 12 audiences).
**D4. Enable review-panel banners** (12 Aug events 526/527; 2 Sep events 524/525) — manual action: PM posts `curl -X POST http://supplier-consent-management-cron.prd.meesho.int/api/v1/events/add-for-review` with `{"events":[{"eventId":524,"eventImageUrl":"...webp","bannerEventName":"Sep First Sunday Maha Sale"},{"eventId":525,...}]}`; on-call runs it; BizOps then schedules review-panel comms for old-panel suppliers. Banner images must be small — the 4501x4501 image covered the whole screen after the experience-panel design-system migration (Sandesh). Owner: Atul Parthasarathy, Garima Khatri.
**D5. FGO disable thread before each sale** (1 Aug `scrap.offers_to_be_disabled_aug_fsms_fgo_sidpid`, 0.386 OCWD; 6–8 Aug `scrap.offers_to_be_disabled_aug_miss_fgo_sidpid` + `_part_1`; 3 Sep `scrap.offers_to_be_disabled_sept_fsms_fgo_sidpid_part_1`; 18 Sep `scrap.offers_to_be_disabled_where_sale_gt_or_equal_to_fgo_sept_miss` + `_day_2`) — process: BizOps (Abhishika) opens the thread, analytics (Chethan) posts the sid-pid scrap plus OCWD impact, Hiran processes the disable, BizOps QCs samples in the debug tool and app. 3 Sep QC found SID 31832 PID 448556609 disabled although it had only an FGO offer and no sale offer → the list must contain only PIDs with a sale offer. From Sep MISS only sale >= FGO cases are disabled (tech handles the rest); day-2 upload was held ("No uploads until the parallel issue is fixed", 19 Sep P0). FGO construct shut down from 25 Sep 2026 (Ritwik). Owner: Hiran S V.
**D6. Other disables** — product-v2 experiment offers are disabled by offer-ops from a disable scrap naming the event (19 Aug event 508, `scrap.fod_pids_pricing_final_2_case_1_users_final_scrap_ab`); opt-out tables by offer id level (7 Aug `scrap.aug_miss_optout_supplier_1670408`; 6 Sep `scrap.sept_fsms_supplier_products_optout`, event 524, 57 rows). Excel-route mall uploads share the same pipeline and get stuck together (2 Sep, Om). A PID still "discounted" after a disable may just be its base price (1 Sep PIDs 465173553, 503692210: price itself Rs 210, no offer served; Om).

## E. Serving dips / infra / capacity
**E1. BNPL redemption down 3–10 AM** (22 Aug, event 435, 26 BNPL offers valid till 31 Dec; repeats flagged 27 Aug 4 PM, 29 Aug, 3 Sep 5 PM) — mixed: 22 Aug BNPL serving fell ~57% 02:40–09:30 while other events were normal; traffic, deploys, cache, event-508 filter ruled out; root cause not identified (Padam). 27 Aug: overall RPS dip, not BNPL — offer-platform gRPC 59.4k vs 67.9k (-12.5%), events 435 -13.3% / 352 -10.3% / 457 -9.6%, price-agg PDP -11.5%, cart -12.8% (Satvik). 29 Aug: audience not refreshed on the AB side (Bhavya Boda). 3 Sep: no serving drop seen (Om). Check: Grafana offer-platform-golang panels 76 (RPS vs -1d), 68 (offers per event), 89 (event 435); upstream price-agg PDP/Cart RPS; AB audience size. Rule: a dip uniform across events is traffic; a single-event dip is offer validity or audience refresh. An offers-served dip alert was added; an audience-size alert is recommended on the AB side. Owner: Padam Mantry, Satvik Dubey, Bhavya Boda, Om Maind.
**E2. Spike in OfferApplyFailedUserNotPartOfAudienceException / redemption timeouts** (6 Sep, AB latency baseline 18.5 ms → 50 ms+, spikes till 10:40 PM) — capacity (downstream): redemption fetches the user's audiences from the AB service to validate FOD/other constructs; if AB fails the offer is not applied; order flow forces success on offer timeouts. Check: offer-platform-golang panel 79 (AB latency). Action: raise in #tech-incident-management; nothing to fix on offers. Owner: Padam Mantry.
**E3. Short serving dip from an upstream incident** (15 Sep 06:45–08:15 FOD drop, MLP issue) — escalated: pricing and offers could not serve a bulk of traffic. Check: envoy-grpc dashboard for `prd-offer-platform-primary` RPS dip and client-abort panels. Rule: offers is a P1 service and never blocks orders. Owner: Hiran S V. (23 Sep "FOD down since morning" was triaged on a call; unresolved in thread; escalate to Ritwik Jain.)
**E4. Panel-side capacity** — see B2 (ES cluster behind the supplier panel) and A6 (Kafka `sp_file_processing_lvl2_topic` lag, `pricing.price_change` lag in F1).
**E5. Onboarding a new caller of offer-platform** (1 Sep OSM/PBD) — manual action: on-call adds `{"client_name":"user-order-orchestrator","client_id":"20038","token":...}` to every namespace (vault), pre-prod first then prd `offer-platform-go-http`; one client id per deployable (OSM already had 20011); caller states use case and peak RPS (`/v3/users/offers`, ~1.4k RPS) and ramps 5→25→50→100%. Rule: high-RPS callers should use the cart Java gRPC client to `offer-platform-cart`, not offer-platform-go-http. Owner: Om Maind, Atul Parthasarathy.
**E6. Environment questions** — pre-prod primary Go deployable is `int-offer-platform` (not int-offer-platform-primary; ArgoCD argocd-shared-int) (9 Sep, Priyanshu Gupta); staging `offer-platform-go-http.stg.meesho.int/v2/offer/create` returning "failed to fetch events" was fixed by on-call once the full curl (minus token) was shared (3 Sep, Om Maind).

## F. Pricing questions that are not offers questions
**F1. Old price shown in the Promotion tab after a price change** (26 Aug SIDs 3545657, 9414, 32211; 14 Sep SID 4762908, catalog 557027141 / PID 1059387493 showing 109/92 instead of 141/131; SID 4800966) — data issue: the panel price comes from product-amplifyr `/api/1.0/product-aggregation` (product-amplifyr-internal.prd.meesho.int, fallback -secondary); the Bigtable ProductEntityMap in supplier-optin [Java] was stale because of consumer lag on Kafka `pricing.price_change` (backend-shared-cluster-5). Check: PAMP response vs ProductEntityMap; Kafka lag panel; Loghouse for the price-change event. Action: lag cleared ("Lag for wednesday has been cleared"); if no lag, ask supplier to resubmit the price change or escalate to product-amplifyr (Aayush Gupta) with PID + expected price. Owner: Satvik Dubey, Aniket Maitra, Gaurav .
**F2. Price lower/higher than the offer %** — stacked Meesho-funded + supplier-funded offers and pricing-side discounts such as `MALL_VRS` (C3); a "still discounted" PID after disable can be its base price (D6). Owner: Atul Parthasarathy, Om Maind.
**F3. Checkout-view offer analytics table; FGO ranking experiment outcome** (28 Aug; 22 Sep) — unresolved / by design: analytics (Bhavya Chandrasala, Abhishek Kumar) owns BI tables; no FGO experiment is running and FGO was shut down 25 Sep (Ritwik).

## G. Process rules stated by the on-call
- File every supplier opt-in issue through the "Supplier Opt-in Issue tracker" workflow in-thread with SID, ticket and sale/event id; on-call cannot act on "which sale optin?" (Satvik 3 Aug, Garima 1 Sep).
- KAMs must read the panel error (bottom-right reason, error excel) before escalating; SOP update requested 21 Aug (Vivek) and WDRP KT for KAMs proposed 3 Sep (Abhishek Arora).
- Old-panel snapshot problems are fixed by re-trigger until migration; new panel became the standard flow from 25 Sep (A2).
- Table uploads: go through offer-ops; get the scrap QCed; Meesho-funded burn needs bizfin approval; use sale-specific events; one big table at a time; stuck → "remaining PIDs" table; verify in debug tool / gold, not silver (D2, D3).
- Disables: FGO thread with OCWD impact and post-disable QC; disable lists only PIDs with a sale offer; freeze all uploads/disables while a P0 offer-integrity issue is open (D5).
- Before each sale: run the add-for-review curl, then review-panel comms (D4).
- Incidents: compare offers-served per event with total/upstream RPS before blaming offers; redemption failures with audience exceptions → AB service; raise in #tech-incident-management; offers never blocks orders (E1–E3).
- Audience leakage claims must be checked against `silver.msg_audience__audience_entity_map` first (C5).
- New API consumers: one client id per deployable, token in vault across namespaces, state peak RPS, prefer the cart gRPC client (E5).
- Never share client tokens in threads; share curls without the token.

## Who answers what (Aug–Sep 2026)
Satvik Dubey → snapshot re-trigger scripts, Kafka lag (`pricing.price_change`, `sp_file_processing_lvl2_topic`), Kibana `prd-supplier-optin-panel`, RPS-dip analysis · Aniket Maitra → stuck download/validation/upload jobs, ProductEntityMap price checks · Gaurav . → new-panel API failures (`/discount-submission/batch`), reconciliation scripts, opt-out consumers, ES incidents · Garima Khatri → upload jobs (meeupp), add-for-review, deals sync, admin-panel checks · Om Maind → stuck scrap tables (gold/silver joins), client ids, staging fixes · Atul Parthasarathy → design/approval questions, audience and event rules, backend table processing · Bhavya Boda → snapshot fixes, serving-dip RCAs · Saket Sarraf → snapshot fixes, product validity, ES recovery · Hiran S V → FGO/disable tables · Padam Mantry → serving/redemption incidents, AB latency · Ritwik Jain → incident command, RCAs (out-of-order create/delete, ES) · Vivek Sharma → escalations, WDRP explanations, SOP · Niku Raj → old-panel snapshot · Priyanshu Gupta → event creation, deployables · Rohit Ranjan → snapshot retrigger, ES scaling · Abhishek Arora (PM) → panel scope, cohort, KAM KT · Abhishika Gurung (PM) → FGO threads, upload coordination, consent tables · Ravi Teja G (BizOps) → event-id sheet, QC, review-panel comms · Parkavi Chidambaranathan / Sai Prajesh (offer-ops) → all scrap uploads and QC · Chethan B R / Bhavya Chandrasala / Sanskriti Gupta (analytics) → scraps, remaining-PID tables, impact sizing · Sandesh Prakashrao Dudhabaware → supplier-panel FE/banners · Pratham Naik → new-panel tabs (Check and Fix) · Aayush Gupta → product-amplifyr prices.

# Part 3 — 1 Jun → 31 Jul 2026 (376 threads, ~320 of them tracker-bot opt-in tickets)

## A. Seller panel errors (supplier-optin)
Template post: "SID: <id> / Issue type: `supplier opt-in issue` / Issue: <text>" tagged @offers-oncall (S07RQRFRW02) — never @channel (Vivek Sharma, 19 Jun). The "Supplier Opt-in Issue tracker" workflow bot auto-replies to every such post; a bot reply is NOT a resolution. ~320 of the 376 threads were this shape; ~130 got only the bot (bursts 16 Jun, 22–23 Jun, 27 Jun, 8 Jul, 28 Jul) — mostly unresolved in thread; escalate to the opt-in on-call (Sanket Jaipuriar / Gaurav / Aniket Maitra). Bot reply: ask which step (download, upload, add products) and the exact on-screen error, then apply A1–A7.
**A1. "Uploaded file is still validating / taking too long to get confirmed"** (16–25 Jun ~110 SIDs; 18–24 Jul ~25 SIDs) — three causes, in order: (a) processing lag: consumer concurrency on Kafka topic `sp_file_processing` was 0 for days, lag cleared in ~1 day (Satvik Dubey 18 Jun); lag again 20–22 Jul ("halved the lag since night", Sanket); on-call retriggers the file per SID ("retriggered, file will get process in some time" — Gaurav, 20–24 Jul); (b) data issue: "There is a validation failure in the file uploaded by supplier for N products" (17 Jun SID 1200661, 12283 products; 24 Jun SID 1596635, 6562) — supplier downloads the error file from the upload page, fixes, re-uploads; (c) by design: no download/upload attempt exists ("Supplier has not tried to download the file" — 24 Jun SIDs 88946, 482292; "i can see in the DB, supplier has not tried either download or upload" — 23 Jun SID 3344681). Check: per-SID file status in product_files / upload-job validation result; the panel already shows red text "issue in the uploaded file" (Vivek, 23 Jul). Action: retrigger, or send the supplier to the error file. Owner: Sanket Jaipuriar, Gaurav, Macha Mohana Harika, Durbasmriti Saha.
**A2. "There are some issues with your uploaded file" / "Issue with pid" / "N products not added"** (4 Jun SID 264140; 1 Jul SIDs 702777, 1255698, 20528, 1730239; 14 Jul SID 3059935; 21 Jul SID 1541228; 24 Jul SID 2365408; 30 Jul SID 163762) — data issue: discount column left blank ("Discounts are not set"), template altered ("Supplier uploaded invalid file. please ask supplier to only update the file he downloaded"), or product invalid per product-amplifyr ("Invalid product. Please remove discounts for this product and upload file again"). Check: open the uploaded file / "Download file with issue" per-row reasons. Action: re-download from the opt-in, edit ONLY columns U and V, re-upload. Owner: Aniket Maitra, Gaurav, Garima Khatri.
**A3. "Something went wrong" while participating / adding products** (1 Jun, 5 Jun, 8 Jun, 12 Jun, 17 Jun 110+ tickets, 25/29 Jun, 1 Jul, 9 Jul, 15 Jul, 18/20/23 Jul, 28 Jul ~85 SIDs, 31 Jul 38 SIDs) — bug (old panel): supplier product snapshot missing / 0 products; "whenever multiple optins are opened together, it chokes the snapshot" (Sanket, 15 Jul). Action: on-call refreshes the snapshot for the SID list (bulk Python re-trigger 26 Jun, Priyanshu Gupta; "This should be resolved for all sids"); structural fix = new opt-in panel rollout (Priyanshu, 10 Jul). Not-a-bug variants: zero inventory (8 Jul SID 4349309), not opted into base so flash is blocked ("Need to participate in the base sale to be eligible for flash", 15 Jun; 18 Jun SID 784072), discount violates configured rules ("Pls read error msg", 30 Jul SID 518986), products already added (31 Jul SID 2189094), mobile browser — try desktop (31 Jul SID 1355665). New-panel bugs: BRP discount set when no BRP price → flash error (16 Jul SID 195076, Garima fixed excel then panel); transient transfer-price downstream failure under load (21 Jul SIDs 2243536, 1151615 — retry); FE hotfix removed a check (24 Jul SID 24301; SID 2261557 PR pending). Owner: Sanket Jaipuriar, Gaurav, Aniket Maitra; new panel → Garima Khatri, Sandesh Prakashrao Dudhabaware.
**A4. "Unable to download the excel / something went wrong on download / stuck at 99%"** (1 Jun, 12 Jun, 19 Jun, 14–17 Jul ~10 SIDs, 24 Jul SID 2231502) — manual action: on-call fixes per SID ("This should be resolved", "File available for Download"); the 99% hang was a bug fixed by deploy on 24 Jul. By design: suppliers with >10 lakh eligible PIDs get no file (backend limit + Excel row limit; 12 Jun 8 SIDs, 2 Jul 16 SIDs, list scrap.supplier_product_oc_10l) — known, deprioritised, no manual discounts for marketplace suppliers (Narayan Soni). Check: download entry for the SID exists; opt-in state ("products added to sale" = already done, 27 Jul SID 2390). Owner: Sanket Jaipuriar, Gaurav, Aniket Maitra.
**A5. "No PIDs to opt in / 0 eligible products / product not visible / PID selection option missing"** (22–26 Jun ~12 SIDs; 24 Jul all suppliers; 16 Jul SID 4434432; 30 Jul SID 702216) — snapshot issue → re-trigger snapshot job (26 Jun bulk). For ALL suppliers at once: opt-in end_date returned by the API was already past (stored in UTC in DB) → extend it (24 Jul, Garima: "this is resolved"). Catalog checkboxes are gated by the authorize-v2 permission API — internal logins never see them; ask the supplier to reduce browser zoom; SID 4434432 unresolved. 0 products in Scylla and ES valid:false → catalog team (30 Jul SID 702216). Owner: Priyanshu Gupta, Garima Khatri, Aniket Maitra.
**A6. Size / paging limits** — by design: node layer supplier-platform-web returns 413 "Request body too large. Maximum file size: 25MB" (LIMIT_FILE_SIZE) (23 Jul SID 878144); opt-in id creation fails with "Something went wrong" when the file is >100MB (5 Jun event 503); opt-in product list pages at 1000 products ("he can go to next pages", 30 Jul SID 289324); bulk Excel opt-in still an experiment (Aditya Vikram). Check: supplier-platform-web logs for the upload API. Owner: Sandesh Prakashrao Dudhabaware (FE), Garima Khatri.
**A7. WDRP on the opt-in page** — "Not Applicable for this product": supplier used the wrong excel template (18 Jun SID 3970897); "issue with pid" on most rows = WDRP discount not set (25 Jun SIDs 179275, 596555, Rohit Ranjan); eligibility is per PID, not per supplier (16 Jul SID 3691563, unresolved); promotion/WDRP price ≠ expected (28 Jul SID 3733228, catalog 399438680): panel shows P-AMP `supplierPricing.prices.basicReturnPrice.inputPrice` — see F1. Owner: Satvik Dubey (diagnosis), pricing team.

## B. Offer not visible / not served
**B1. Supplier discount live but no sale tag on app** (4 Jul PID 495288648, SID 1226671, price Rs 16, 5%) — by design: discountAmount = floor(min(pct*price, max)); <Re 1 floors to 0. Check: serving curl returns the offer. Owner: Sai Prajesh / Dileep Kumar Nagudasari.
**B2. RV discount table uploaded, not reflecting** (4 Jul scrap.rv_disc_with_capping_july_miss_26) — manual action: uploaded too late, cache had no offers; SLA is upload ≥1 day before sale; 0% sscat rows must go (min 1%). Owner: Rohit Ranjan.
**B3. Table uploaded, job COMPLETED, nothing served** (31 Jul NDP on event 497; 11 Jun FOD on event 501; 25 Jun event 505 scrap.sample_scrap_with_some_discounts) — data issue: offers are created only for an ACTIVE event; expired event silently creates nothing. Check: event validity; offers panel for the event id. Action: re-upload against an active event (507 for NDP) and re-trigger creation with a fresh start time. Owner: Om Maind, Priyanshu Gupta.
**B4. "NDP offers not visible" (9 Jun), "dev env offer not applied" (24 Jun)** — unresolved in thread; ask for event id, offer id and a PID; escalate to Padam Mantry. Platform gap: the upload job reports COMPLETED even when the event is expired and zero offers were created — treat COMPLETED as 'file accepted', not 'offers exist'; verify with `product_supplier_offers(tier=db)` on a sample pid/sid.

## C. Wrong / multiple offer served
**C1. WaaS parent vs child SID offers differ, orders leak to parent** (6 Jun SID 223732 → 3738801; 25 Jun SID 1499891) — bug: WaaS-flow serving flag was switched off during a migration and never re-enabled; "Fix is deployed" (Om Maind). Check: Grafana mq-consumers-golang, prd-offer-platform-go-http create-disable topic volume; price_aggregator logs for the sub-order. Stopgap: per-event tables scrap.waas_child_offers_replicated_event_<eventId> of child SID x PID from gold.offers_master (no 0% WDRP rows, flash show_timer TRUE, row_id column required). Owner: WaaS team; Atul Parthasarathy, Om Maind.
**C2. FOD offers "disabled" from admin panel but still redeeming** (3 Jul event 319, ~20 uuids; 23 Jul ~150 uuids + tranches) — bug: event 319 was extended past its original end date, so panel disable fails silently; offers were also cached after DB disable. Action: on-call disables in DB and flushes the offer cache; requester verifies with sum(rate(OFFER_REDEEMED_value{}[5m])) by (exported_type) (type "fod"); create a NEW event instead of extending; panel fix deployed ~1 Sep. Owner: Padam Mantry, Rohit Ranjan.
**C3. Flash price lower than base** (28 Jul SID 4469018, 437 vs 360) — base and flash are separate events with separate prices; on-call fixed the price, supplier must re-add products to flash. Owner: Aniket Maitra.
**C4. BRP discount on FGO where opt-in says BRP null** (1 Jul scrap.fgo_case_3) — escalated: opt-in uses silver.msg_supplier_optin__supplier_optin_product_map_audit_v2, FGO/product-amplifier uses silver.price__product_supplier_price_map_change_log; they disagree; reconcile before disabling. Owner: Rohit Ranjan, Vivek Sharma; decision Narayan Soni / Abhishika Gurung. On-call action (copy for the Do line): disable the offer ids in the DB, then flush the offer cache for those ids; confirm with the redemption metric; further disables on an extended event go through on-call with the id list, and a NEW event id replaces the extended one.

## D. Scrap uploads, disable tables, event creation
Sale events: 488 / 489 June FSMS base / flash ("June First Sunday Maha Sale"), 494 / 495 July MISS base / flash ("July Maha Indian Savings Sale"), 522 / 523 Aug MISS base / flash; 457 Mall Deals; 319 FOD (extended, do not reuse); 470 seller reinvestment; 491 MCO locked deals (live 00:00–00:01 on D-1 for wishlisting); 497 old NDP (expired), 507 NDP new flow (ZK-whitelisted, extend rather than add), 516 NDP test; 501 expired (FOD on Mall); 503 daily-deals opt-in; 505 "Exclusive Offers" test; 510 → opt-in 439; opt-in 441 = Aug MISS (1, 2, 9 Aug); 526 = 16 Aug North Indian States Regional Festive base.
Table patterns: review-panel output scrap.offers_to_be_created_{base|flash}_<Mon>26_<SALE>_master_v5_1st_final_batch2 (+ _remaining, split scrap.offers_part_1..10_<sale>); BAU scrap.<mon>_bau_discounts_<...>_<ddmmyy>_true; Mall scrap.mall_<mon>_<sale>_supplier_base_discounts_formatted, scrap.<mon>_miss_mall_supplier_id; disables scrap.seller_reinvestment_disable_YYYY_MM_DD, scrap.deal_zone_offer_disable_DD_MM_YY, scrap.offers_to_be_disabled_<sale>_fgo_sidpid[_N]; RV scrap.rv_disc_with_capping_<sale>; locked deals scrap.<sale>_locked_deals_aud_<audId>_offer_upload_platform_N; opt-out scrap.optout_sid_pid_batch1_july_miss; WaaS scrap.waas_child_offers_replicated_event_<eventId>.
**D1. Upload stuck "In Progress" at 66–99%** (3 Jun 97%, 5 Jun 98%, 30 Jun 95%, 2 Jul 95%, 27 Jul 93–96% 2M rows, 29 Jul 66%) — root cause never stated; manual action every time: do NOT re-upload the whole table; diff against gold.offers_master (gold.offers_master_updated excludes PROCESSING; dedupe sid x pid with max_by(status, updated_at)) for pairs without offers, upload the delta under a NEW name, split very large tables into parts; on-call may ask BizOps to hold further uploads meanwhile (1 Jul). Check: processed vs total offer count on offers side (e.g. 373944 of 390444). Owner: Padam Mantry, Om Maind, Bipul Kumar; delta tables Chethan B R / Vivek Kumar.
**D2. Disable table stuck in "Accepted"** (15 Jul, 23 Jul seller_reinvestment) — manual action: on-call needs event id (470) plus SID/PID list; after completion confirm no newer offers were uploaded on the same PIDs. Owner: Bhavya Boda, Padam Mantry.
**D3. Upload failure alerts from wrong-schema tables** (4 Jun locked deals) — data issue: one-column table → "All will fail"; verify schema against a known-good table; one table per construct, not per audience id. Owner: Bipul Kumar.
**D4. Sale dates changed after event creation** (27–28 Jul Aug MISS: 1–2, 8 → 2, 8–9) — upload with the ORIGINAL event dates; backend remaps ("1st Aug will be remapped to 2nd, 8th Aug; 2nd Aug will be remapped to 9th"); presto tables are not remapped; offers uploaded with new dates must be disabled and re-uploaded. Check: admin.meeshosupply.com/v3/promotions/debug?currentTab=getOfferList&productId=<pid>; QC again at midnight. Owner: Atul Parthasarathy.
**D5. Enable review panel for a sale** (2 Jun 488/489, 26 Jun 494/495, 29 Jul 522/523) — POST supplier-consent-management-cron.prd.meesho.int/api/v1/events/add-for-review with {eventId, eventImageUrl, bannerEventName}; 404 after copy-paste = non-breaking spaces in the curl; "EventDetailsEntity not exist in Cache and Mongo DB for eventId" = wrong ids in the SCM events Mongo collection (was 483/484) → fix, then restart the service to drop the cached ids; check-and-fix discounts appear hours after the data sync; review panel showing "no products"/stale (2 Jul SIDs 150314, 543605, 744425, 2888278, 56487) = daily sync failed → trigger manually. Owner: Atul Parthasarathy, Amiy Tiwari, Pratham Naik.
**D6. Bulk disables** (FGO 2–4 Jul 3 batches; deal zone 2.2L 14 Jul; 112 Mall PIDs 7 Jun) — run by an engineer from a sid x pid scrap table; each batch needs QC confirmation and day-1/day-2 OCWD impact in thread; Meesho-funded offers are urgent (every hour costs). Owner: Hiran S V, Vivek Sharma.
**D7. Event / opt-in creation errors** — expired event cannot take offers (11 Jun 501); opt-in creation "Something went wrong" = file >100MB (5 Jun 503); daily-deals opt-in creation (1 Jul) unresolved — share full opt-in config for pre-prod repro (Garima Khatri); NDP new-flow test events need ZK whitelist (2 Jul 516; Rohit extended 507 instead).
**D8. New manual-upload construct** (26 Jun FOD for 0–1 OD cohort, scrap.fod_pids_pricing_final_2*) — create event with sub event type "First Order Discount", offer type Deals, PRODUCT_V2 template, on-call validates, 100-row internal test, then admin-panel upload; tell on-call before lakh-scale uploads (3 x 2.2L). Owner: Priyanshu Gupta.

## E. Serving dips / infra / capacity
**E1. Offer count per event rising → 5xx / grpc-14 UNAVAILABLE on prd-offer-platform** (29 Jun event 457 Mall Deals, 161k → 255k per 5 min) — Grafana offer-platform-golang "Offer Count by Event Id"; event owner said quantum unchanged; RCA never posted — unresolved; escalate to Nirgam Gondi / Vivek Kumar (Mall) and Priytam Jee Pandey.
**E2. FOD redemption rate dropping** (9 Jul from 5 pm) — redemption re-arch deploy + canary failures (redeem-cart threshold too low to alert), reverted; 4:30–7 pm gap unexplained in thread. Owner: Padam Mantry.
**E3. FOD redemption drop during platform outage** (23 Jul) — by design: GCP node incident dropped cart RPS to ~0 (envoy-proxy, prd-order-service); not an offers issue. Owner: Padam Mantry.
**E4. RV widget traffic on a non-sale day** (27 Jul, ~15–20 RPS) — growth experiment wgid 51281 for 1–4 OD users; discounted RV is sale-day only. Owner: Ishika Gajwani / widget team.
**E5. Dependency CVE on Meesho/offer-platform** (1 Jul axios → 1.16.0) — assignee raises PR, same-day deploy, updates tracker sheet. Owner: Padam Mantry → Harsh Chaudhary.

## F. Pricing questions that are not offers questions
**F1. Promotion/WDRP price differs from supplier's WDRP** (28 Jul SID 3733228, PID 828432556) — panel displays product-amplifyr `POST /api/1.0/product-aggregation` (supplierPricing: true) → basicReturnPrice.inputPrice; confirm with price-agg-go-widget.prd.meesho.int FetchProductPrice; route to pricing team.
**F2. Sale discount applied on MSP instead of base price** (30 Jun SID 1195770, catalog 472863892, 239 vs 193) — no on-call reply; pricing team question.
**F3. Which BRP is right** — opt-in audit_v2 vs pricing price_map_change_log (1 Jul); pricing table is the system source.
**F4. Base vs flash price differ** (28 Jul) — separate events, separate prices.
**F5. Discount rounding** — floor to whole rupee; <Re 1 = no discount (4 Jul).

## G. Process rules stated by the on-call
- Tag @offers-oncall, not @channel, for opt-in issues; one SID per post with the exact error; confirm with the supplier after "resolved" and reply in-thread with leftovers (Vivek Sharma, Sanket, Aniket).
- Before escalating a "stuck" file, verify the supplier actually downloaded/uploaded (DB shows attempts) and read the red validation text / error file (Priyanshu, Durbasmriti, Gaurav).
- Suppliers must upload the same excel they downloaded, editing only columns U and V; blank discounts or altered templates are rejected (Sanket, Gaurav, Garima).
- Offers go live only on ACTIVE events; never extend an expired event — create a new id (Om Maind, Atul, Rohit).
- Upload offers with the event's original dates when sale dates change; backend remaps (Atul).
- Stuck scrap uploads: delta-table re-upload from gold.offers_master under a new name; share the query with on-call; hold large uploads while a stuck job is debugged (Padam, Om Maind, Bipul).
- RV tables ≥1 day before sale; manual uploads done before the pre-sale indexing cutoff (5 PM on 5 Jun); BAU/Mall tables by Friday for a Monday go-live (Rohit, Vivek Sharma).
- Every bulk disable batch carries QC + OCWD impact; review-panel changes for Mall suppliers also go by mail for the record (Abhishika Gurung).
- Engineers do not push ad-hoc/test offers on live sale events — ops (Sai Prajesh, Parkavi) owns uploads and QC (Atul).
- Review panel per sale is enabled by the add-for-review curl; PM QCs visibility afterwards (Abhishek Arora, Atul).
- Catalog/opt-in page rendering bugs (image size, login after node change, page responsiveness) belong to the supplier-panel FE team, not offers (Sandesh).

## Who answers what (Jun–Jul 2026)
Sanket Jaipuriar → old-panel opt-in: snapshot refresh, file retrigger, lag; Gaurav (display "Gaurav .") → file processed / retrigger / invalid-file verdicts (Jul); Aniket Maitra → "something went wrong" batches, file verdicts, flash price fixes (Jun, late Jul); Macha Mohana Harika, Durbasmriti Saha → validation-failure and no-download verdicts (17–25 Jun); Satvik Dubey → sp_file_processing lag, >10 lakh PID limit, P-AMP pricing lookups; Priyanshu Gupta → snapshot re-trigger script, new-construct onboarding, new-panel rollout; Garima Khatri → new opt-in panel (BRP bug, end_date fix, page size); Sandesh Prakashrao Dudhabaware / Vatsal Bhupendra Patel → supplier-panel FE (413 limit, hotfixes, login, image size); Vivek Sharma → routing, old vs new panel, process; Atul Parthasarathy → sale events, date remap, review-panel curl, WaaS triage; Om Maind → expired-event uploads, stuck 2M-row uploads, WaaS serving fix; Padam Mantry → FOD disable + cache flush, redemption dips, stuck tables; Rohit Ranjan → RV cache, BRP sources, FOD root cause, ZK events; Bipul Kumar → scrap schema and delta-table workaround; Bhavya Boda / Hiran S V → disable tables; Amiy Tiwari / Pratham Naik → SCM Mongo event ids, review-panel sync; Parkavi Chidambaranathan / Sai Prajesh / Chethan B R → BizOps uploads and delta tables; Abhishek Arora / Abhishika Gurung / Prabhakar Dwivedi / Narayan Soni → PM decisions (sale dates, FGO disables, opt-in limits).
