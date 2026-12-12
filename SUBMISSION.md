# Store Chief

## Project name

Store Chief

## One-line pitch

One desk for every LOAR store, product, sale, and social stat, with Grok Bot on a confirm-before-it-acts MCP connector.

## Description

Store Chief is a native desk for LOAR, the studio behind loar.fun. It puts every shop, product, sale, and social stat in one place, and it gives Grok Bot an MCP connector so the assistant can read the desk and draft the next step. Nothing is posted, sent, or charged until the owner confirms it. The Overview states how many stores are linked, how many products exist, and what sold this month. A missing number stays not connected. The 12 December 2026 public snapshot is loaded: 24 units and 15 seller accounts. No shop has a listing yet, so each seller product count is 0, with the next step still needed to sell. Add a store without pasting a key. The secret name is shown, and the value stays in 1Password. Tracked links still redirect, and an anonymous visit does not count as a click. Checkout does not charge.

## Tech stack

Python 3.12 standard library, a small JSON snapshot, SQLite for the ledger, and a browser desk. MCP is Streamable HTTP at `/mcp` plus a local stdio mode. No third-party packages.

## 1Password

Secret values are not in the repo or the form. The desk shows the name to save in 1Password, such as `CULTS3D_API_KEY` or `STORE_CHIEF_MCP_TOKEN`. Each agent process receives only the names its job needs. Outputs are scanned, and the leak line stays `secrets leaked: 0`.

## Grok Bot

Grok Bot connects to `POST /mcp` with `Authorization: Bearer <STORE_CHIEF_MCP_TOKEN>`. Read tools answer from the ledger and the snapshot. Write tools return a pending approval. The signed-in desk confirms. Demo mode still does not send, post, or charge.

## Links

- Live: https://store-chief.apps.grok.bot
- GitHub: https://github.com/EcosystemNetwork/Store-Chief

## Two-minute demo

0:00 Open https://store-chief.apps.grok.bot?tour=1 while signed in. The tour banner walks the same four stops. Read the Overview sentence: 0 stores linked, 0 products, and not connected for this month's sales.

0:20 Scroll Your stores. Point at Cults3D: Needs your key, 0 products, profile link, and the payout step.

0:40 Open Stores in the sidebar. Select Printables. The summary links the profile. The table says No products yet, then the step still needed to sell.

1:00 Click Add store. Pick Etsy. Show the read-only key name and the line "Don't type your key here." Cancel.

1:20 Open Social. Followers and views are the saved public snapshot. YouTube subscribers say not connected, because no LOAR channel was found.

1:40 Open Agent desk. Ask "Which stores still need a key?" Point out that nothing is posted or charged without an OK. Mention Grok Bot uses `/mcp` and a token that lives only in 1Password.
