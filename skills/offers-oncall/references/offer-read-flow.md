# Offer read flow: timeslot remapping (why cache ≠ DB is usually BY DESIGN)

Sources: Confluence "Use Modified Time Program Slots for Offer Read Flow" V1 (5593858141), V2 (5598707873),
V3 (5626658857, the implemented one); offer-platform-go `internal/domain/productsupplier/entity_mapper.go`.

## The mechanism (V3 — sale date remapping)
When a sale's dates move after offers were created (e.g. 1/2/9 Aug → 2/8/9 Aug; the Oct–Nov MBS/MDS cycle),
offers are NOT rewritten in Scylla. Instead:
1. Cache miss → Scylla row fetched → **`ConvertEntityToOfferMapping` remaps the timeslots** using the ZK config
   `event.modifiedOfferReadSlots` (`enabled`, `newGoEventId`, `legacyBaseEventId`, `legacyFlashEventId`,
   `newGoDateMap`, `legacyDateMap`: source date → one or more `{targetStartDate, targetEndDate}` windows, IST).
2. The **remapped** `OfferMapping` is returned to the service AND written to mCache by the cache-aside write-back.
3. Cache hits return the remapped slots as-is (never remapped twice — remapping is not idempotent).
4. **Scylla keeps the original slots forever.** So for a remapped event:
   `tier=db` = original dates, `tier=cache` and `tier=service` = remapped dates. **This is correct behaviour.**
   Legacy BASE slots can fan out (1 Aug → 2 Aug AND 8 Aug), multi-day slots are shifted and capped to the target window.
5. Rollout/rollback is cache invalidation + the sale-start warmup job (`meeup/offer_cache_warmup`), so a mixed
   population right after a mapping change can briefly serve both original and remapped slots.

## The other mechanism (V2 — program `modified_time_slots`, disable-and-recreate)
`program_table.modified_time_slots` in meesho-event-service-go is the preferred schedule when a program moves.
Read path filters offers whose interval is not inside an effective slot; an async consumer on topic
`offer_timeslot_modification` then **disables the old offer and creates a replacement** with shifted + capped slots
(`disabled_by=PROGRAM_TIMESLOT_MODIFICATION`, `disabled_reason=PROGRAM_SCHEDULE_MODIFIED`, idempotency key
`modification_id`). So after a schedule change you expect to see: the old offer **DISABLED** + a **replacement offer**
(same name/discount/audience, new timeslot, new id). A DISABLED offer with an old slot is not a bug by itself.
Legacy offers (event_id, no program_id) resolve via ZK `legacy_go_event_program_map` ("494:1004:100006,…").
Movement of more than 15 days is unsupported (Scylla POM TTL buffer) → product creates a new event instead.

## How to tell "remapped by design" from "stale cache" (do this BEFORE saying out of sync)
1. `offer_details(id, tier=db)` → note `event_id`, `program_id`, `status`, original timeslots.
2. `zk_config()` → is `event.modifiedOfferReadSlots.enabled` true, and is this offer's `event_id` one of
   `newGoEventId` / `legacyBaseEventId` / `legacyFlashEventId`? Do the cache slots fall on the configured target dates
   for the DB slot's source date? → **remapped by design**. Say: "cache holds the remapped slots (sale moved X→Y per ZK
   modifiedOfferReadSlots); Scylla intentionally keeps the original."
3. If `program_id` is set: `events(mode=byid, id=<event_id>)` → does the program have `modified_time_slots`? → the V2
   path; a DISABLED old offer is expected, look for the replacement offer on the same product-supplier (`tier=db`,
   same name/program, newer id). Report both ids.
4. Only when neither explains the difference (event not in the ZK map, no modified slots, cache slot not derivable
   from the DB slot by any configured window) call it **stale cache** and give the purge route under Next checks.
5. If the offer is DISABLED, lead with that: nothing can serve it regardless of slots; the slot difference is secondary.

## Vocabulary
- "POM" = product-offer mapping row for (product_id, supplier_id) in Scylla keyspace `offerplatform`.
- Timeslot keys look like `start_ms#end_ms`, IST, `[start, end)`.
- `currentvalid` tier = offers whose (effective/remapped) slot contains now.
- Sale events: Go event ids (e.g. 1006, 1007) with programs (BASE/FLASH/AD_*); legacy Java event ids (e.g. 522/523).
