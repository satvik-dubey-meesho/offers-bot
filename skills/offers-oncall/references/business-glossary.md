# Business glossary — the words #offers-product-tech uses

Read this when a question comes from a PM / BizOps / seller-support person rather than an engineer. They say "MDS",
"flash deal", "additional discount", "WDRP error", "scrap table", "sale tag" — the tools speak event ids, program ids,
constructs and tiers. This file is the translation layer. Sources: Confluence 5456265241 (Promotions opt-in), 5833162788
(day-wise applied discount), 5676367927 (Additional Discount), 5735776471 (MBS timeline), 4926505352 (FOD re-arch),
5412388941 (Payment offers IDD), Padam Mantry's event-expiry heads-up in #offers-product-tech (26 Oct 2026).

## Sales and events (prd ids as of Oct 2026 — verify with `events(mode=byid)` / `events(mode=active)` before relying on them)

- **MBS / MDS / MISS / FSMS** — the sale family: Mega Blockbuster Sale (main window 2–16 Oct 2026), Maha Diwali Sale
  (25 Oct–10 Nov), and the two September sub-sales (FSMS 6 Sep, MISS 19–20 Sep). All four are **one Go event (1007)**
  whose `end_time` is pinned to 10 Nov and whose `start_time` is rolled forward at each cutover; serving uses
  `modified_time_slots` (the read-time remap), never the event window. Legacy Java twins exist per sub-sale (e.g. BASE 522 /
  FLASH 523 for an earlier sale; **576 = "Maha Diwali Sale (MDS) - Flash"**, `event_category=FLASH`, 23 Oct–2 Nov).
- **2026 sale events seen in the channel** (legacy Java ids; base / flash pairs): June FSMS 488 / 489; July MISS 494 / 495;
  Aug MISS 522 / 523 (review panel 526 / 527 = 16 Aug regional); Sep FSMS review 524 / 525, deals 550 / 551; Sep MISS review
  524 / 525; MBS mall 569; MDS mall base 575 / flash 576; combined supplier panel = Go event **1007**; regional panel 1008;
  Mall Deals 457; MCO locked deals 491; NDP old 497 (expired) / new 507 (ZK-whitelisted; extend it, do not add); FOD 319
  (extended once — never reuse), 501 (expired), 508 FOD Deal Program (valid till Dec), 564 Mall FOD 0-1 default (never
  reuse); seller reinvestment 470 (client_id 10000 uploads); daily-deals opt-in 503; "Exclusive Offers" test 505.
  Two rules behind most "uploaded but nothing served": offers are created only on an **ACTIVE** event (an expired event
  silently creates nothing; create a new event rather than extending an expired one), and when sale dates move, upload
  with the event's **original** dates — the backend remaps (`modified_time_slots`); presto tables are not remapped.
- **Programs under event 1007** (program_table): 100011 `BASE`, 100012 `FLASH`, 100022 `DEALS_FOR_BASE`, 100023
  `DEALS_FOR_FLASH`, 100028 `AD_BASE` (ADDITIONAL_DISCOUNT_FOR_BASE), 100029 `AD_FLASH`. Day windows per program type
  live in ZK `appliedDiscountDayPlans` (AD first 2 days, Deals first 3, BASE/FLASH all days).
- **Daily Deals** — 555 Meesho Daily Deals, 556 Bonus Daily Deals (Oct), 573 / 571 (Nov); Mall Daily Deals 457.
  Deal offers are **deferred**: opting in only records the discount; the live offer is created later when ops attaches
  an assortment / time window (deal-discount consumer writes into the same Scylla partition under the destination event,
  map key `<dealProgramID>#0`). Deal vs sale: the deal **competes** on PRP with the sale stack, it does not stack.
- **Mega Offers (Combo)** — 557, 558, 559, 563 (end 30/31 Oct 2026). Seller-panel "Mega Offer participation" questions
  are supplier-optin questions (opt-in id / task state), not offer-platform ones.
- **Mall** — Mall Flash (576 under MDS), Mall Daily Deals 457, Mall Activation Offer (FOD) Test 505. Mall offers are
  uploaded by BizOps as **scrap tables** (see below), not through the seller panel.
- **FOD** = First Order Discount (new-user 0→1 offers): events 413 User Growth – Resurrection (FOD), 505, 508 FOD Deal
  Program; served through **audiences** (audience id → offer ids), one offer per construct like "12.5% up to ₹15".
  Several active FOD offers on overlapping audiences → cart offer can flip; the highest discount is supposed to win,
  the on-call fix is to disable the older offer. (`filterFirst01BRPOffer` in the read path is the 0→1 user filter — a
  different "BRP" from the pricing tier below; do not conflate.)
- **NDP** = New Deals Program (upcoming offers: NDP_STCG 506; `upcoming_ndp_offers` tool, Redis `NDP_FUTURE:<pid>_<sid>`
  zsets, kill switch `DisableNdp`).
- **Flexi / FGO** = Flexi Growth Offers (352 Flexi offers – DU v1): seller sets a discount on the FLEXI page; FGO offers
  are created through their own path with INPUT_INTERVAL slots (see `currentvalid` notes in SKILL.md).
- **Payment offers** — BNPL 435 (Meesho Pay Later First Discount), 530 BNPL Repeat, 574 BNPL_MBS_SALE; UPI / card
  offers are "payment-method" constructs (`construct_offers(paymentmethod, …)`), filtered by request `c_tags`
  (offer with no tags always passes; `fgo` / `ndp` tags route to dedicated event filters). **"App shows UPI price X but
  COD price Y"** is a payment-method offer on top of the product offer — compare `paymentmethod` constructs, not POM.
- **Category / brand / warehouse** — 432 Category Offers, 442 Category Days, 453 Meesho Funded Offers, 448 Warehouse
  RTV, 449 Warehouse supplier-level, 431 DEALS-AFFILIATE, 470 seller reinvestment (BizOps uploads daily scrap tables).
- Event owners (PMs) as of 26 Oct 2026 are in Padam's heads-up: Sri Gubera Sambath (Mega/Daily Deals), Harsh Kumar
  (affiliate), Sangam Kathiyal (FOD 413), Madhulika Adimoolam (BNPL 435), Pranjal Gautam (BNPL 530/574), Nimisha Singh
  (442), Lakshay Gupta (505), Deepshikha (506), Abhinav Krishna (508/560), Harshita Sethi (352), Sai Prajesh (432/453/
  457), Ayan Rajvanshi (448/449). Tech owners: Vivek Sharma, Ritwik Jain, Narayan Soni, Padam Mantry, Om Maind.

## Seller panel vocabulary (supplier-optin)

- **Base / Sale opt-in** — the seller's discount on the sale (BASE program). Panel for < ~1,000 eligible products,
  **bulk excel** above that. Opting in creates the offer immediately, time-bound to the sale.
- **Flash** — sits under the sale; inherits the parent BASE discount and adds `y` on top (`x+y`); one offer per flash
  slot; eligible only if the product has a BASE discount. "Something went wrong in flash event" → check the task /
  work-unit state (`optin_task`) and that BASE exists for the product.
- **Additional discount (AD)** — stacked for the first days only: `AD_BASE = x+z`, `AD_FLASH = x+y+z`; seller enters one
  `z`, ops opens one opt-in on AD_BASE that powers both programs; AD without BASE → 400 for the whole request
  (`ErrDependencyDataMissing`). "Base opted out but additional shows opted in" = the AD row survived a BASE removal
  only if the dependency fan-out failed — check `optin_supplier_products` `participated_programs`.
- **Deals (Daily Deal)** — panel-only, deferred offer creation (above). "Use deal discount for sale" is a consent flag in
  `optin_db.supplier_deal_discount_consent`; a non-consented deal never competes.
- **Which discount applies on a day** — one comparison on effective PRP: FLASH if present else BASE; deal vs sale →
  higher PRP (tie → sale); then AD replaces the winner only when strictly greater; Price Drop overlays the same way.
  The panel's "applied discount" / day bands are a **read-side projection** (`applied_discounts_by_day`), not a store.
- **PRP / BRP** = premium / basic return price tiers (pAmp `PREMIUM_PRICE` / `BASIC_PRICE`); the discounted BRP must stay
  below the discounted PRP. **WDRP** = Wrong/Defective Returns Price = the BRP tier in panel wording. Historically sellers gave two discounts
  (Meesho price + WDRP price) = two supplier-funded offers. **WDRP discounting is being removed** behind a per-seller
  Abacus flag: for experiment sellers the WDRP discount is recorded empty and ignored; the WDRP *price* still flows.
  "WDRP error" / "WDRP prices not showing in Base 21 days panel" / "WDRP shows in additional but not in base" are
  supplier-optin validation issues (min-discount floors, the "silent-drop guard" that drops a product when the WDRP
  price would sit at/above the discounted Meesho price, excel row checks). Point at `optin_input_discounts` and the
  enrichment view; the fix is usually on the pricing/panel side, not offer-platform.
- **Limited window / "Opt-in open for first 3 days"** — an opt-in with its own `start/end_time`; products missing from
  it are an eligibility (`valid` flag, program dependency) question → `optin_supplier_products(valid=…)`.
- **Discount floor** — discountAmount = floor(min(pct × price, max)); under ₹1 it floors to 0, so a 5% discount on a ₹16
  product shows no sale tag although the offer is live (4 Jul 2026). Base and flash are separate events with separate prices.
- **Transfer price** is per (product, program), constant across day bands; **supplier_input_price** is per band.
- **PDR** = product discount recommendation (ML, `optin_pdr_recommendations`): the % the panel suggests per product. It is
  only a suggestion; a stored discount equal to it was still submitted by the seller (`created_by supplierID_<sid>`,
  client 20032 = supplier panel). Client ids: 20032 supplier panel, 10000 table/scrap upload (`client_id='10000'`).
- **Discount without consent** ("37% applied, seller only gave 9%") → trace which program/opt-in wrote the row:
  `optin_input_discounts(supplier_id, event_id, product_ids)` shows every `<program_id>#<slot>` entry and its opt-in;
  a BizOps scrap-table upload (Mall / brand) creates offers outside the seller panel.
- **Manual disable of SID×PID** — BizOps sends a disable scrap table (`scrap.discount_removal_*`); on-call runs the
  disable job against the event (e.g. 1007). "Sale tag not visible but offers active in debug tool" = serving/tagging
  side (pamp / catalog), not offer-platform, when POM `currentvalid` shows the offer.

## BizOps vocabulary

- **Scrap table** — a lake table (`scrap.<name>`) BizOps uploads with (supplier, product, discount, slot) rows; the
  Airflow `JOB_V2_backend_offers_*` DAGs / meeup `offer_create` jobs turn it into offers. Announced in-channel as
  "Uploading Mall table … with quantum N — scrap.sale_<who>_<date>" (create) or `scrap.discount_removal_*` (disable).
  "Offers from my scrap table are not visible" → was the DAG run successful, does `gold.offers_master_updated` show the
  rows (the `description` column carries the scrap table name), and only then POM / `currentvalid`.
- **Quantum** — row count of an upload.
- **Pre-caching** — before a sale start, every MDS/MBS (PID, SID) offer is loaded into the cache; anything created or
  changed after the pre-cache run may not show at sale start (QC must finish before it). Caches that go stale and for
  how long: Java event cache (Redis) 1 h; offer-platform-go in-process event map 6 h; supplier-optin-go program cache
  15–30 min; Java offer-platform Caffeine 3 h. "Panel still shows UPCOMING/LIVE wrong" after a cutover = these TTLs.
- **MBS offer dashboard** — Apps Script dashboard (Priyanshu Gupta / Padam Mantry): valid offers and listings per
  program per hour, QC sampling with debug links. Point PMs there for counts; the bot does the per-id checks.
- **gold.offers_master_updated** — lake view of offers (description, dates, program); the bot cannot query the lake —
  give the on-call the SQL under *Next checks for on-call*.
- **Debug tool** — the admin panel page `admin.meeshosupply.com/v3/promotions/debug?currentTab=getOfferList&supplierId=<sid>&productId=<pid>`
  (backed by `/admin/debug/panel/product-supplier/:pid/:sid`); the bot's `product_supplier_offers(pid, sid, tier=…)`
  reads the same data. "Active in debug tool" = present in POM/DB; it says nothing about cache warm-up or widget tagging.
- **Sale cache warm-up** — on sale eve (MDS: 12 PM on 22 Oct 2026; MBS: afternoon of 8 Oct) a script loads every sale
  PID×SID offer into cache. Offers created or re-created after it are not served in the 12–1 AM slot and appear after the
  cache clears at ~2–3 AM. First check for any "offer disappeared / not visible at sale start" report.
- **Mall events (2026)** — MBS mall 569; MDS mall Base 575, Flash 576; supplier opt-out scrap tables go to event 1007.
- **Price shown vs offer %** — app price = IP − supplier discount (the offer) + shipping for the zone (COD price) − prepaid
  discount (UPI price); user-level offers and pincode change it per user. Only the "supplier discount" part is offers.
- **SX** — seller-experience team; discount opt-out / removal requests go through SX and are honoured only when the applied
  discount is discrepant with what the seller set, never to undo a seller's own mistake.

## Platform vocabulary the bot must map

- **web vs app different discount for the same PID** — offers can be targeted by client / user_context and by
  audience; compare `user_product_supplier_offers` with the two user contexts and check `audience_offers(mode=ab)`;
  payment-method offers add on top. Different discount on web and app is possible by design when the audience or
  client filter differs; say which filter did it.
- **Multiple active offers on one audience / PID×SID** — serving picks the highest discount; if the cart offer flips
  between two, both are live: list them (`product_supplier_offers tier=db`), name the older one as the disable candidate.
- **offer_id_update with two offer ids for one product** — the seller deleted and re-added a flash discount: a re-add
  creates a **new** offer id; the deleted id must be DISABLED in POM — compare `db` vs `currentvalid`.
- **Production rate on `offer_change_events`** — infra capacity question: use the mq-producers dashboard PromQL in
  `references/mq.md` (`MQ_SUCCESS_value` by MQ_ID) for the last sale as the baseline.
- **gRPC client onboarding for user offers API** — route to the tech owners (Vivek Sharma / Ritwik Jain): client id +
  allowlist in `app.client_auth`, host/port per env in `references/services.md`, timeouts in `references/offer-platform.md`.


## #offers-ops vocabulary (KAMs, category ops, BizOps — read 2026-12-04 from the channel; meanings marked [inferred] come from usage, not a doc)

- **OC** — order contribution: the share (%) of Meesho's orders that a set of suppliers / catalogs accounts for; "Plat OC"
  = the whole platform's, "Ideal OC" = the OC the sale is targeting (eligible cohort), "Base Opted OC" / "Flash Opted OC"
  = OC of suppliers who opted into the BASE / FLASH program [inferred]. Posted daily as a table ("JFM Sale optin till now
  on current plat oc"); never derive it from service counts — quote the latest #offers-ops post with its date.
- **OCWD / OCWTD** — opted OC *with discount* submitted (the suppliers actually gave a discount, not just opted in);
  OCWTD / "Time Weighted" = the time-weighted variant used for the sale target [inferred]. "B+F OCWTD" = base + flash.
- **LL / leadlist** — the list of (supplier, product) pairs eligible for a LEADLIST opt-in; lives as a lake table
  (`scrap.<sale>_leadlist_pid_…`, `scrap.sid_calling_ll_…`, `scrap.winter_sale_supplier_leadlist`) owned by category ops /
  analytics, uploaded to the opt-in as `eligible_product_url` / `eligible_supplier_url`. "PID LL" / "SID LL" = product-
  level / supplier-level lists. Adding a seller = changing the list and re-uploading it (admin panel), not an engineer.
- **Tool open / tool close / extend the tool** — the opt-in window (`opt_in_start_time` / `opt_in_end_time`) opened,
  closed or extended from the admin panel ("Opt-in Tool opened for JFM 2027 Sale", "MISS tool has extended to 4th
  December"). `optins_by_event` reads it; #offers-ops announces it with @channel.
- **Calling / campaign / KAM campaign / connect ratio** — KAMs phone the leadlist sellers to get them to opt in; "attempted
  1 OC", "32 % connect ratio", "55 % agreed" are campaign-funnel numbers, not platform numbers.
- **Cohorts** — Power Sellers / Potential Power Sellers / Potential Churn / Churned; Mall vs marketplace; "holdout cohort"
  (a control group reached by KAMs + agency); "Gen AI FSMS non-opted" (a cohort picked by the agency).
- **QC / QC call / manual testing sheet** — the pre-sale check of "offer serve time & discount %" on sample catalogs,
  done by ops with engineering before the sale starts ("2 QC calls" for Dec 6 + Winter sale).
- **Serving discount data** — the lake table of the discounts that will be served (what the QC compares the app against);
  shared by engineering "once the tool gets close"; `references/datastores.md` / Superset, not a service endpoint.
- **MISS / FSMS / MBS / JFM / Winter Mela / Dec FSMS** — sale names → event ids (table above); "JFM 2027" = the
  Jan–Feb–Mar sale whose opt-in opened 3 Dec 2026; "Winter sale / Winter Mela" = the SSCAT-restricted winter-wear sale
  (148 sscat ids) opened 23 Nov 2026 from the admin panel.
- **Sourcing** — getting sellers to opt in with discounts before the sale ("Jan will have less days to source").
- **Admin panel** — the ops UI that creates events, programs, opt-ins and opens / closes tools; every change it makes is
  posted in #event-update-channel (`event_audit`).
