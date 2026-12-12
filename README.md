# Store Chief

A chief of staff for standing a catalog shop up from one line, built for the 1Password × Grok workshop track and meant to be reused on a real launch afterward.

The desk opens on LOAR, an AI cinematic universe studio (loar.fun) that sells 3D printable models, game assets, and minis on several marketplaces. The Stores view lists every shop, what still blocks a sale, and a draft first listing. Nothing is posted. A workshop-catalog brief such as `holiday gifts for gamers under $50` still runs the original Fake Store path: the chief settles price against a 30% margin floor, and the builder writes a static storefront.

```bash
python3 -m workshop smoke
# secrets leaked: 0
```

## LOAR stores

The home store is Store Chief itself, at `/shop`. It has draft LOAR products (variants, inventory, a test checkout, orders, and expiring downloads). Demo checkout does not call Stripe and does not charge a card. `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` belong only to the payments agent.

`python3 -m workshop stores` prints each external channel, its status, and its blockers. Shopify is listed as not connected. Profiles that already exist use Google sign-in, so the desk stores no passwords and no login email. Gumroad is an existing account whose login is named `LOAR_GUMROAD_LOGIN` and is not given to any agent. TurboSquid SquidGuild, Daz 3D, and MakerWorld Exclusive stay parked because their programs require exclusivity.

A draft pack for a live or in-progress shop has a title, description, the ten LOAR tags, a suggested price, and the brand image sizes (avatar 1000×1000, banner 1600×400, logo 860×118). Etsy still needs a 2000×2000 product render. Printables’ draft is $8, above the $5 minimum. The preview store uses Fraunces, DM Sans, and the LOAR colors. Payout and tax details are still missing, and no product file exists yet, so every pack is marked draft.

## Two-minute demo

0:00 Open the desk (`python3 -m workshop serve`, then http://127.0.0.1:8765). The org chart is the team. Each card lists the secret **names** that process is allowed to see. The chief and the builder see none. The model gateway is the only card with `XAI_API_KEY`.

0:25 The brief is already filled in. Press **Run the desk**. The log is the delegation: demand, catalog, pricing, then the chief.

0:50 Pricing wants to win the shelf. The chief will not go under the margin floor (`floor = cost / 0.70`, cost is 62% of list).

1:10 Open the WD 4TB Gaming Drive conflict. The floor is about $101 and the brief caps the rack at $50, so the drive stays off the store. The rack is the highest-rated in-budget inventory, and the store says so instead of pretending those SKUs are gaming hardware.

1:30 The brass meter reads **secrets leaked: 0**. The access matrix shows the names observed in each process. Values are not printed.

1:45 Open the store. Add something to the cart. The order desk has the checklist and sample order `WO-1001`.

2:00 That report is the launch. The same pipeline is the CLI. `--live` swaps the fixture writer for Grok.

## Grok Bot MCP

Grok Bot connects to Store Chief as a custom MCP connector. The transport is Streamable HTTP.

| | |
| --- | --- |
| Path | `/mcp` |
| Method | `POST` |
| Header | `Authorization: Bearer <STORE_CHIEF_MCP_TOKEN>` |

The desk page at `/mcp-desk` shows the full URL (this host plus `/mcp`), the tool list, recent calls (tool, time, and ok or error), and pending approvals. It does not show the token. Local stdio, for a client on this machine, is `python3 -m workshop mcp`. Stdio has no bearer header. The HTTP endpoint always requires one.

`STORE_CHIEF_MCP_TOKEN` is a random string of at least 32 characters. Generate it with `python3 -c 'import secrets;print(secrets.token_urlsafe(48))'` and keep it only in 1Password (or pass it with `op run`, the 1Password SDK, or the app secret of that name). The desk compares the header in constant time and never writes the value to a log, the ledger, or a response. The leak meter scans for it. If the name is missing or shorter than 32 characters, `/mcp` returns 401 and `python3 -m workshop mcp` refuses to start. The token opens `POST /mcp` only. It does not open `/mcp-desk` or any other desk route.

Read tools answer over the token. Draft tools stay drafts. `publish_product`, `issue_refund`, `send_reply`, `post_listing`, `post_content`, `add_manual_entry`, and `import_csv` return a pending approval and do not write, post, send, or charge. `approve_action` cannot confirm them. The signed-in desk at `/mcp-desk` confirms. That confirmation still does not send, post, or charge. It reports what would have happened. An uncharged home-shop order can be marked refunded there, with `charged` still false. Social tools are `get_social_summary`, `list_top_content`, `build_tracked_link`, `draft_post`, `draft_video_metadata`, and `get_content_calendar`.

### Tonight

1. In Grok Bot, add a custom MCP connector. URL is the published origin plus `/mcp`. Header name `Authorization`, value `Bearer` and the token from 1Password.
2. Ask: **how did the stores do today?** Grok Bot calls `get_daily_brief`.
3. Ask it to draft a listing for the Cults3D mini. It calls `draft_listing`. The draft stays a draft.
4. Ask it to post that listing. It calls `post_listing` and gets a pending approval. Open `/mcp-desk`. The call list shows the tools, and the approval is waiting. Nothing was posted.

### Routines to paste into Grok Bot

**8 AM daily brief.** Every day at 8:00, ask Store Chief how the stores did today. Call `get_daily_brief` and tell me profit, sales, anomalies, and the next step.

**New sale or refund.** Check Store Chief for a sale or a refund since yesterday. Call `list_activity` with type `sale`, then again with type `refund`. If either list has a new row, tell me the store, the amount, and the title. Do not refund anything unless I confirm an approval.

**Monday profit.** On Monday, call `get_profit_summary` with `since` last Monday and `until` last Sunday. Report profit and the per-store breakdown.

## Run it with no keys

Python 3.11 or newer. No third-party packages.

```bash
python3 -m workshop smoke
python3 -m workshop policy
python3 -m workshop run "winter jackets under $60"
python3 -m workshop serve
```

`smoke` and `run` default to demo mode, which needs no network and no API key. The web desk is demo-only, so a shared URL cannot spend a model budget. Demo mode mints an in-memory sentinel for every secret name, hands each agent only its own row, and scans outputs for those sentinels.

`python3 -m unittest discover -s tests` covers the desk, the margin floor, least privilege, the 1Password loader, HTML escaping, and a live model call against a local OpenAI-compatible server.

## Live Grok

The model client speaks the OpenAI-compatible API at `https://api.x.ai/v1`. Default model is `grok-4.7`. Override with `LLM_MODEL` and `LLM_BASE_URL` if you point it at another compatible host (`LLM_PROVIDER` is that base URL plus the model name).

```bash
op run --environment "$OP_ENVIRONMENT_ID" -- python3 -m workshop run "holiday gifts for gamers under $50" --live
```

If the call fails or the output is not usable JSON, the desk keeps the local draft and still writes the store. The key stays in the model-gateway process. It is not written to the report, the store, or the log.

## 1Password

Start the process under `op run` so the environment comes from 1Password and not from a file in the repo. Do not put values in a dotenv, a log, or the brief.

```bash
export OP_ENVIRONMENT_ID="<environment-id>"
op run --environment "$OP_ENVIRONMENT_ID" -- python3 -m workshop run "holiday gifts for gamers under $50" --live
```

Provision these names in that environment:

| Name | Who receives it | What it is for |
| --- | --- | --- |
| `XAI_API_KEY` | model gateway only | Grok at `https://api.x.ai/v1` |
| `MARKET_DATA_API_KEY` | demand only | Reserved for a trend vendor. Presence is recorded. The value is not logged. |
| `CATALOG_API_KEY` | sourcing only | `Authorization` header when the catalog requires one. Fake Store ignores it. |
| `SHOPIFY_ADMIN_TOKEN` | sourcing only | Used only when `CATALOG_SOURCE=shopify` |
| `COMPETITOR_API_KEY` | pricing only | Reserved for a price-intelligence feed. The current quote is a local model. |
| `ORDER_WEBHOOK_SECRET` | ops only | Reserved for order webhooks. The checklist records the grant, not the value. |
| `OP_SERVICE_ACCOUNT_TOKEN` | no agent | Optional. The broker can use it for `op run` or the SDK. It is never copied into an agent. |
| `STORE_CHIEF_MCP_TOKEN` | MCP bearer check only | At least 32 characters. Generate it with `python3 -c 'import secrets;print(secrets.token_urlsafe(48))'` and keep it only in 1Password. Grok Bot sends it as `Authorization: Bearer <token>` on `POST /mcp`. It is not given to research, listings, tracker, or the model gateway. |
| `YOUTUBE_API_KEY`, `YOUTUBE_OAUTH_TOKEN`, `X_BEARER_TOKEN`, `TIKTOK_ACCESS_TOKEN`, `META_ACCESS_TOKEN`, `PINTEREST_ACCESS_TOKEN`, `DISCORD_BOT_TOKEN` | social and content only | Read access for YouTube, X, TikTok, Meta, Pinterest, and Discord. Neither agent posts. |

`OP_ENVIRONMENT_ID` is the environment id, not a secret, and it is not given to agents.

The parent may hold every value, because that is how `op run` injects an environment. Each specialist is a subprocess with a fresh environment: a short baseline (`PATH`, `HOME`, locale) plus the names in its policy row. The chief, the builder, and a leak check see no vendor secrets. `python3 -m workshop policy` prints the same table.

If a name is missing from the parent environment and `OP_ENVIRONMENT_ID` is set, the broker runs `op run --environment <id> -- python -c …` and reads the JSON in memory. Stderr from `op` is discarded so a failure cannot echo a value. An optional SDK path resolves `OP_REF_<NAME>=op://<vault>/<item>/<field>` when the `onepassword-sdk` package is installed. The supported path on stage is `op run`.

The scanner reports `secrets leaked: 0` or the count, plus the secret **names** and which agent output contained them. It does not repeat the values. Any hit is redacted out of the store files before the report is written.

## Owners beyond this demo

LOAR is the built-in demo workspace. Each future owner's books are a separate slice of the ledger (`workspace_id`). There is no sample Shopify shop. Shopify remains a connect card only.

If this desk is published for owners outside the Cursor team, sign-in has to be the product's own identity, not Cursor team access and not a password typed into the app. The fit is an OAuth or magic-link login that maps the person to a workspace, with each owner's connector keys still loaded from that owner's 1Password vault. That sign-in is not built.

## SETUP: vault LOAR Stores

Create the four Environments before the service account. A service account's environment access is fixed when the account is created, so an environment added later is invisible to it. If the service account already exists, create a new one that includes **social**.

Vault **LOAR Stores**, one item per platform. The value never goes in the repo, a dotenv, or the desk log. Load a role with `op run --environment <id> -- …` or the SDK.

| Environment | Process | Names |
| --- | --- | --- |
| research | Research | `XAI_API_KEY` only |
| listings | Listings | `ETSY_KEYSTRING`, `ETSY_ACCESS_TOKEN`, `EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET`, `GUMROAD_ACCESS_TOKEN`, `CULTS3D_API_KEY`, `MYMINIFACTORY_ACCESS_TOKEN` |
| tracker | Tracker / ops | `KOFI_VERIFICATION_TOKEN`, `PATREON_CLIENT_ID`, `PATREON_CLIENT_SECRET`, `PATREON_ACCESS_TOKEN`, `ETSY_READONLY_ACCESS_TOKEN`, `EBAY_READONLY_ACCESS_TOKEN`, `GUMROAD_READONLY_ACCESS_TOKEN`, `GMAIL_ACCESS_TOKEN` |
| social | Social and content | `YOUTUBE_API_KEY`, `YOUTUBE_OAUTH_TOKEN`, `X_BEARER_TOKEN`, `TIKTOK_ACCESS_TOKEN`, `META_ACCESS_TOKEN`, `PINTEREST_ACCESS_TOKEN`, `DISCORD_BOT_TOKEN` |

`ETSY_SHOP_ID` and `MYMINIFACTORY_USERNAME` are ids, not secrets. `LOAR` is the MyMiniFactory username.

Checklist, one item in the vault, then the variable in the Environment named above:

1. **xAI** — create a key at the xAI console. Item `xAI`. Put `XAI_API_KEY` in **research**.
2. **Etsy** — [Etsy Open API v3](https://developers.etsy.com/documentation/) app. The keystring is `ETSY_KEYSTRING` (listings). OAuth token with listing scopes is `ETSY_ACCESS_TOKEN` (listings). A separate token with receipt read scope is `ETSY_READONLY_ACCESS_TOKEN` (tracker). Shop id is `ETSY_SHOP_ID`.
3. **eBay** — [Sell APIs](https://developer.ebay.com/api-docs/sell/fulfillment/overview.html). App id and cert id are `EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET` (listings). A user token limited to `sell.fulfillment.readonly` and `sell.finances` is `EBAY_READONLY_ACCESS_TOKEN` (tracker).
4. **Gumroad** — [Gumroad API](https://gumroad.com/api) access token. `GUMROAD_ACCESS_TOKEN` (listings). A sales-read token, or the same token if Gumroad will not split them, is `GUMROAD_READONLY_ACCESS_TOKEN` (tracker). Do not paste one value into both items unless Gumroad only issues one token; then keep it only in tracker if you are not uploading through the API.
5. **Cults3D** — GraphQL at `https://cults3d.com/graphql`. Create an API key on Cults. `CULTS3D_API_KEY` (listings). Basic auth username is the public nickname `LOAR`.
6. **MyMiniFactory** — [API v2](https://www.myminifactory.com/api-doc/index.html) OAuth client, for objects and uploads only. `MYMINIFACTORY_ACCESS_TOKEN` (listings). Sales and payouts are not in that API; they come from email.
7. **Patreon** — [API v2](https://docs.patreon.com/) client, scopes `campaigns` and `campaigns.members`. `PATREON_CLIENT_ID`, `PATREON_CLIENT_SECRET`, `PATREON_ACCESS_TOKEN` (tracker).
8. **Ko-fi** — Webhooks page, not a REST API. Copy the verification token to `KOFI_VERIFICATION_TOKEN` (tracker). Point the webhook at `/api/kofi`.
9. **Gmail** — OAuth client with `gmail.readonly`. `GMAIL_ACCESS_TOKEN` (tracker). Used for Printables, Thangs, Mercari, Unity Asset Store, Creative Market, Fab, CGTrader earnings mail, and MyMiniFactory sale mail.
10. **Stripe** — test-mode secret key and webhook signing secret. `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` stay on the payments agent, not in these three environments.
11. **Grok Bot** — generate the token with `python3 -c 'import secrets;print(secrets.token_urlsafe(48))'` and store it as `STORE_CHIEF_MCP_TOKEN`. Keep it only in 1Password and load the desk with `op run`, or set the app secret of the same name. Do not paste the value into chat, a log, or the repo. Grok Bot's custom connector sends `Authorization: Bearer <that token>` to `POST /mcp`.
12. **Social** — create the **social** environment before the service account. Put these names only there: `YOUTUBE_API_KEY` (YouTube Data API v3 key), `YOUTUBE_OAUTH_TOKEN` (Analytics and channel==MINE), `X_BEARER_TOKEN` (X API v2, for @LOAR_FUN and @GotBagsofCrypto), `TIKTOK_ACCESS_TOKEN` (Display API, not TikTok Shop), `META_ACCESS_TOKEN` (Instagram and Facebook Graph API), `PINTEREST_ACCESS_TOKEN` (API v5), `DISCORD_BOT_TOKEN` (guild member counts). The social and content agents are the only processes that receive them. Content drafts are not posted.

The sample books already show the YouTube video **Cinematic mini tour** driving an $8 mini sale through the tracked link `loar-yt-mini`. The Social section of the desk lists accounts, the calendar, and that revenue. `get_social_summary` and the daily brief say the same thing.

The home screen defaults to the real public snapshot from 12 December 2026. Missing numbers stay “Not available,” with the reason and a note that a key or login is still needed. Owner accounts (@GotBagsofCrypto, @ericnans, TikTok @gotbagsofcrypto) stay on the list and are left out of the brand total until the toggle includes them. Sample data is the other switch, and it still runs checkout, sales, and the practice P&L. A later capture loads with `python3 -m workshop import-units loar_units.json`.

The hierarchy is workspace, then brand, then business unit. LOAR is the demo brand, and the home screen is that brand: revenue, profit, margin, audience, views, engagement, orders, top products, top content, and one timeline. Each unit contributes one audience number, one engagement number, and one revenue number, with the source beside it. `get_brand_dashboard` and `compare_brands` read the same view. Sample Press is a second sample brand so the comparison has two columns. It is not a shop.

Each shop and channel is its own business unit under its brand. A row opens that unit’s analytics and P&L. YouTube views, watch time, subscribers, and estimated revenue are Analytics API metrics. Thumbnail CTR is the Reporting API reach report. RPM is derived. X impressions and followers are API v2; creator payouts are manual. TikTok views and followers are the Display API; Creator Rewards are manual. Grok Bot can call `list_business_units`, `get_unit_analytics`, and `get_unit_pnl`.

```bash
op run --environment "$OP_ENVIRONMENT_TRACKER" -- python3 -m workshop serve
```

Demo mode does not need any of these. The ledger shows sample rows, and the leak check still reports `secrets leaked: 0`.

## Reusing this for a real store

The catalog sits behind `workshop.catalog.load_catalog`.

- `CATALOG_SOURCE=auto` tries `https://fakestoreapi.com/products` and falls back to `workshop/fixtures/products.json` if the API is unreachable. This VM's network is often refused by Fake Store; the fixture is a snapshot of that catalog.
- `CATALOG_SOURCE=fixture` skips the network. Tests and `smoke` use it.
- `CATALOG_SOURCE=shopify` with `SHOPIFY_STORE_DOMAIN=your-store.myshopify.com` calls the Admin API (`2024-10`) using `SHOPIFY_ADMIN_TOKEN`. The domain has to be a `*.myshopify.com` host. The token is sent as a header and never logged.

To take it to a real launch:

1. LOAR's own shop is the home store at `/shop`. Shopify is an optional channel and is not connected. `SHOPIFY_ADMIN_TOKEN` stays with sourcing for a later sync, and it is not required to sell.
2. Replace `pricing.quote` with a live competitor feed. Leave `pricing.decide` where it is, so a model or a feed cannot price under the margin floor.
3. Demo checkout on `/shop` records an order and does not call Stripe. A live Stripe Checkout session is started only by the payments agent, which is the only process with `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET`.
4. Add a specialist by adding a row to `POLICY` in `workshop/config.py`. Do not hand it `XAI_API_KEY`. Call the model through the gateway.
5. Keep launching the process with `op run --environment`, so values never land in the repo.

The generated shop is plain HTML, CSS, and one cart script under the run directory (`var/runs/<id>/store`). Any static host can serve that folder on its own.

`python3 -m workshop build` writes `dist/` with the desk UI and a saved demo store for a static preview. The interactive desk is the Python server.
