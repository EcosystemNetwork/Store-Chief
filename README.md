# Store Chief

Store Chief is a native e-commerce desk for LOAR. It brings every store, product, sale, and social stat into one place, and it exposes an MCP connector so Grok Bot can read the desk and draft work. Nothing is posted, sent, or charged until you confirm it.

The live desk is [https://store-chief.apps.grok.bot](https://store-chief.apps.grok.bot). The source is [https://github.com/EcosystemNetwork/Store-Chief](https://github.com/EcosystemNetwork/Store-Chief).

## Features

- Overview: one sentence for linked stores, product count, and sales this month. Missing numbers say not connected.
- Stores: all 15 seller accounts, 3 parked programs, and the rest of the 24-unit public snapshot from 12 December 2026. Each row has a status, a profile link, and the next step still needed to sell.
- Products: no shop has a listing yet, so seller product counts are 0 and the table says "No products yet."
- Social and YouTube: saved public counts only. A missing count stays not connected.
- Agent desk: ask a question. Drafts stay drafts. Refunds, posts, and sends wait for your OK.
- Home shop at `/shop`: draft LOAR products and a test checkout that does not charge a card.
- Grok Bot MCP at `POST /mcp`.

## Secrets stay in 1Password

The app stores secret **names**, never values. Add a value in 1Password, or in the app Secrets card, under the name the desk shows. Do not paste a key into the Add store form, a chat, or this repo.

Public ids, not secrets: Cults3D username `LOAR`, MyMiniFactory client id `store_chief`.

`STORE_CHIEF_MCP_TOKEN` is one you create. It must be at least 32 characters. Generate it with:

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
```

Keep that value only in 1Password, and send the same value as `Authorization: Bearer <token>` from Grok Bot. Every other key is optional. Without it, the desk keeps the saved snapshot.

## Security

- The owner desk, order pages, downloads, saved runs, and the raw snapshot require a signed-in viewer.
- `POST /mcp` accepts only that bearer token. The token cannot approve, post, send, charge, or write the ledger. Those stay pending until the signed-in desk confirms them.
- A tracked link still redirects. It is counted only for a signed-in viewer or a signed link token. Anonymous hits do not write a row.
- Clicks, the Ko-fi webhook, and `/mcp` are limited to 30 requests a minute per address.
- Outputs are scanned for secret values. The meter reads `secrets leaked: 0` when none appear.

## Setup and run

Python 3.11 or newer. No third-party packages.

```bash
python3 -m workshop smoke
python3 -m workshop serve
```

Open http://127.0.0.1:8765. Tests:

```bash
python3 -m unittest discover -s tests
```

Load a later public snapshot with `python3 -m workshop import-units loar_units.json`.
