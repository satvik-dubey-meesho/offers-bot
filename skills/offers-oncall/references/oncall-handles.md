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
