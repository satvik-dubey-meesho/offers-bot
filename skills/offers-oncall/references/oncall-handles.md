# On-call handles — whom the bot tags in *Do:* (one group per answer, only when a human must act)

Write them as Slack mentions: `<!subteam^ID>`. Verified from Slack user groups on 2026-12-03.

| When the action is… | Tag | Handle |
|---|---|---|
| anything on offer-platform-go / supplier-optin-go / event-service: disable an offer, re-trigger, extend an event, check a consumer, config flip | `<!subteam^S07RQRFRW02>` | @offers-oncall |
| a design/ownership decision on the offers platform (new client onboarding, contract change, capacity) | `<!subteam^S07RTAPUTCL>` | @offers-backend (Karthik K, Narayan Soni, Kavis Khandelwal, …) |
| the price shown ≠ offer % (shipping, prepaid/UPI discount, MALL_VRS, pincode), promotion/WDRP price wrong, pricing.price_change lag | `<!subteam^S036VSFCMMM>` | @supplier-services-oncall (Pricing team on-call — "for any pricing related issues") |
| offer is live in POM but the product is missing from a widget / CLP / Flash Sale collection (catalog-to-widget tagging), homepage | `<!subteam^S09D3KAU3EG>` | @discovery-widget-platform-oncall |
| the product is missing from a CLP / feed / sort-filter result although the offer is live (OFS, Feed Entity, Entity Scoring, Wishlist) | `<!subteam^S09CK63QQAZ>` | @discovery-feed-oncall |
| catalog validity / taxonomy says the catalog is invalid, catalog attributes | `<!subteam^S0BHCETC96H>` | @cnt-taxonomy (Taxonomy Ops escalations) |
| security review / key approvals | `<!subteam^S02TA1C5RLP>` | @security |
| devops / CI / infra (ArgoCD, nodes, ingress) | `<!subteam^S0276B95C2G>` | devops-tech group |

No user group exists for these — name the channel or person instead:
- Kafka / MQ broker-side issues (all topics lagging, partition leader churn, rebalance storms across services): "post in #platform-mq with topic + consumer group + window".
- Supplier panel front-end not loading / UI bugs: Rajendra Choudhary (supplier-panel FE on-call per known-cases) — mention by name, no group.
- Data platform / scrap-upload pipeline capacity: DP team via the Mall upload thread; no group.

Rules
- A by-design answer tags nobody. A pure "what is X" tags nobody.
- When two teams could own it, tag the one whose *system holds the fact* (the price → pricing; the tagging → widget).
- Named individuals from `known-cases.md` ("Who answers what") may be mentioned by name in *Do:* when the known case
  names them, but the mention that pages is the group handle.
- Unknown owner → `<!subteam^S07RQRFRW02>` and say "owner to confirm".


## Escalation levels (the prefix of every *Do:* line)

| Level | Meaning | Who acts | When |
|---|---|---|---|
| L0 | by design / self-serve | the seller, the PM, nobody | the rule explains what they see (leadlist eligibility, tool closed, price rule, deferred deal offers) |
| L1 | ops / KAM action | KAM, category ops, seller support, BizOps | retry, re-upload with the template, share SID + PID + time, extend the tool, fix the leadlist |
| L2 | offers on-call | `<!subteam^S07RQRFRW02>` | a platform fault PROVEN by a tool result in the card (error line, failing count, stuck task, mapped-but-not-served) |
| L3 | another team | the handle from the table above | the fact lives in their system (price, widget, feed, taxonomy, MQ broker, panel FE) |

Ops / product questions start at L0 / L1 and climb only on proof; "the seller says it is broken" is not proof.
