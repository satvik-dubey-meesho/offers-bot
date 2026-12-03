# Getting offers-bot its own Bifrost key — what to raise, where, in order

Mirrors exactly what Feedie's feed-widget-bot did on 23–27 Oct 2026 (same kind of read-only on-call bot):
security thread https://meesho.slack.com/archives/C03NEDBG53M/p1792749597051949 · cost thread
https://meesho.slack.com/archives/C0A4YTA18LR/p1793112073037669. Devops (#devops-tech) answers every "how do I get a
key" with "raise it via ai-gateway-portal.meeshogcp.in" — the Confluence note about posting in
#meesho-llm-inference-gateway is the old way.

## 1. Portal — ai-gateway-portal.meeshogcp.in → Access requests → New

| Field | Value |
|---|---|
| Service | `offers-bot` |
| Team | `offers` |
| BU | `supply` (metadata-server lists offer-platform under supply; if the dropdown only has Tech, use Tech like Feedie) |
| Environments | `prd` |
| Models | `vertex/claude-opus-4-6` (asia-southeast1) — the model every eval ran on. Add `vertex/claude-sonnet-4-5` (asia-southeast1) as a cheaper fallback. If the portal does not list 4.6 for asia-southeast1, take the region it offers; Feedie took `us` for Opus 5. |
| Monthly cap | USD 200 |

Justification (paste):

> Read-only Slack bot for the offers on-call (@offers-oncall, Meesho/offer-platform-go and supplier-optin-go). On-call
> questions today need 10–15 manual checks across Grafana (Envoy/gRPC, mq consumer lag, mCache, Scylla), Kibana, the
> offer-platform and supplier-optin debug endpoints, Confluence and the code. The bot runs an on-call playbook via the
> Claude Agent SDK over read-only tools and answers in-thread with a verdict, the key metrics, evidence links and what to
> check next.
>
> Data sent to the model
> • The on-call's question and the earlier messages of that Slack thread (internal ops chatter: offer / product /
>   supplier / event / opt-in ids, topic names, alert text).
> • Read-only tool results: Prometheus series and Kibana counts via UCL; offer-platform-go `/debug/code/*` and
>   supplier-optin-go `/debug/*` GET responses (offer ids, discounts, timeslots, audience ids, opt-in state, product
>   validity flags); code snippets via Smaran; Confluence text.
> • No customer PII. Supplier and user ids appear only as opaque numbers (no name, phone, address, GST, bank).
> • Secrets never reach the model: Slack tokens and the virtual key live in the service environment, not in prompts.
>
> Sensitivity: Internal / Confidential (offer configuration and service state). Nothing regulated.
>
> Controls
> • Read-only by construction: every tool is a GET; writes, web fetch, shell and file edits are disallowed in code by a
>   tool-permission gate; `gh` restricted to GET. The debug endpoints exposed are GET only (no delete/post routes).
> • Per-question cost cap (USD 5) and turn cap (40); wall-clock timeout 7 min; the gateway logs every request.
> • Runs on vm-demand-pfeed-pfeed-flink-1-prd-ase1 (GCP prd, internal IP only), Slack Socket Mode (outbound only, no
>   public endpoint); secrets in a root-owned 0600 env file; service runs as an unprivileged user.
> • Channel allowlist in code (`OFFERS_BOT_CHANNELS`); today #offers-test, then the offers on-call channels.
>
> Expected volume: ~100 questions/month; measured USD 0.3–1.1 per question on Opus 4.6 → USD 30–110/month; USD 200 cap.
>
> Sample prompts
> 1. "@Offers Bot is offer-platform healthy right now?"
> 2. "@Offers Bot what is the consumer lag on the offers topics?"
> 3. "@Offers Bot product 123 / supplier 456 — why is the cache showing a different timeslot than the DB?"
> 4. "@Offers Bot supplier 456 says it opted in to event 316 but the offer isn't live — what happened?"
> 5. "@Offers Bot we got a Kafka_Consumer_Rebalancing_Alert for supplier-optin-worker — what does it mean?"

## 2. Security — post in #security-tech, tag @security (the portal gives you this block; paste it as-is)

```
Hi @security
Security approval request – AI Gateway
Request: <portal link from step 1>
Service: offers-bot · Team: offers · BU: supply
Requester: satvik.dubey@meesho.com
Environments: prd
Models: vertex/claude-opus-4-6 (asia-southeast1), vertex/claude-sonnet-4-5 (asia-southeast1)
Justification: <the justification above>
Please review in the thread and, once cleared, approve the request in the portal.
```

Protocol opens a SECREV ticket (Low, 5-day SLA for Feedie). Expect the same two questions Sourav asked Feedie:
*which channels will it read* and *do they contain sensitive info* → "#offers-test and the offers on-call channels;
service issues and ids, no customer data". And *can the Slack app be locked to those channels* → "Slack scopes are
workspace-wide, so it is locked two ways: the bot token only reads channels it is invited to, and the code allowlist
(`OFFERS_BOT_CHANNELS`) refuses everything else; DMs off until IT approves them."

Same thread, same ask as Feedie: have security also approve the Slack app install (App ID A09L32JR7J5, scopes in
`slack-app-manifest.yaml`) — that is what the pending #admin-helpdesk request is waiting on.

## 3. Manager — approve in the portal

Your manager gets the request in the portal; Feedie's was approved there by the manager before Finance.

## 4. Finance — Jira service desk + #server-cost-approval

Raise a ticket at https://meesho.atlassian.net/servicedesk/customer/portal/2359 (SCA), then post:

```
Hi @Vaishali Yadav @Nikita Dugar
Need cost approval for an AI Gateway (Bifrost) key for offers-bot, the offers on-call Slack bot.
Cost: USD 200/month ceiling (prd). Measured usage is ~USD 0.3–1.1 per question on Claude Opus 4.6,
~100 questions a month, so expected spend is USD 30–110; the 200 is the hard cap. New key (nothing to migrate).
Ticket: <SCA link>
Manager and security (SECREV-<n>) have already approved on the AI gateway portal; Finance is the last step.
```

Finance asked Feedie one thing: "already running and migrating, or a new key?" — answer: new key.

## 5. After the key arrives (portal → Keys)

```bash
# .env.vm: comment the CLAUDE_CODE_OAUTH_TOKEN line, uncomment the two ANTHROPIC_* lines with the new key
deploy/vm/push-secrets.sh satvik.dubey@10.138.1.42 -i ~/.ssh/google_compute_engine
```
`push-secrets.sh` then writes `OFFERS_BOT_MODEL=vertex/claude-opus-4-6`; verify with one question in #offers-test,
then revoke the personal token (`claude setup-token` list in your Claude account) since the bot no longer needs it.
