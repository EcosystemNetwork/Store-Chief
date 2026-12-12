"""One connector per platform. Live calls run only when that agent's token is set.

Verified against public docs in December 2026:
- Etsy Open API v3, eBay Sell Fulfillment and Finances, Gumroad v2 sales,
  Patreon API v2, and Cults3D GraphQL are real read APIs.
- MyMiniFactory API v2 lists objects. It has no sales resource.
- Ko-fi has a payment webhook and no REST API.
- CGTrader's REST API uploads models and lists orders the user bought.
  It does not report seller earnings.
- Printables, Thangs, Mercari, Unity Asset Store, Creative Market, and Fab
  have no seller sales API we can call. Those sales arrive by email.
- YouTube Data API v3 and Analytics API, X API v2, TikTok Display API,
  Meta Graph API, and Pinterest API v5 are real read APIs. TikTok Shop is
  a separate commerce API. Discord's official guild endpoint returns member
  counts, not post engagement. Ko-fi stays a webhook. Patreon stays API v2.
  Both are community, not storefronts.
"""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

from workshop.ledger import SOURCES, TYPES

ETSY_RECEIPTS = "https://openapi.etsy.com/v3/application/shops/{shop_id}/receipts"
EBAY_ORDERS = "https://api.ebay.com/sell/fulfillment/v1/order"
EBAY_PAYOUTS = "https://apiz.ebay.com/sell/finances/v1/payout"
GUMROAD_SALES = "https://api.gumroad.com/v2/sales"
PATREON_CAMPAIGNS = "https://www.patreon.com/api/oauth2/v2/campaigns"
CULTS_GRAPHQL = "https://cults3d.com/graphql"
MMF_OBJECTS = "https://www.myminifactory.com/api/v2/users/{username}/objects"
GMAIL_LIST = "https://gmail.googleapis.com/gmail/v1/users/me/messages"

# How each store's sales are observed. Listings may differ. See module doc.
PLATFORM_SOURCE = {
    "shopify": "api",
    "amazon": "api",
    "woocommerce": "api",
    "etsy": "api",
    "ebay": "api",
    "tiktok-shop": "api",
    "gumroad": "api",
    "stripe": "api",
    "paypal": "api",
    "square": "api",
    "patreon": "api",
    "cults3d": "api",
    "myminifactory": "email",
    "kofi": "webhook",
    "printables": "email",
    "thangs": "email",
    "mercari": "email",
    "unity": "email",
    "creative-market": "email",
    "fab": "email",
    "cgtrader": "email",
    "renderhub": "manual",
    "meta-ads": "manual",
    "google-ads": "manual",
    "tiktok-ads": "manual",
    "store-chief": "native",
    "youtube": "api",
    "x": "api",
    "tiktok": "api",
    "instagram": "api",
    "facebook": "api",
    "pinterest": "api",
    "discord": "api",
    "turbosquid": "manual",
    "daz": "manual",
    "makerworld": "manual",
}

# Honest connect cards. Keys are names only. The ledger never stores the value.
PLATFORMS = (
    {"id": "shopify", "name": "Shopify", "source": "api", "environment": "listings", "secret": "SHOPIFY_ADMIN_TOKEN", "steps": "Create a custom app on the shop. Put the Admin API token in the listings environment as SHOPIFY_ADMIN_TOKEN. Also set SHOPIFY_STORE_DOMAIN."},
    {"id": "amazon", "name": "Amazon Seller Central", "source": "api", "environment": "listings", "secret": "AMAZON_REFRESH_TOKEN", "steps": "Register an SP-API app (Login with Amazon). The refresh token is AMAZON_REFRESH_TOKEN in listings. Orders and finances are read by the tracker with the same seller authorization."},
    {"id": "woocommerce", "name": "WooCommerce", "source": "api", "environment": "listings", "secret": "WOOCOMMERCE_CONSUMER_SECRET", "steps": "Create a REST API key on the store. Consumer key and secret go in listings. The site URL is WOOCOMMERCE_SITE_URL and is not a secret."},
    {"id": "etsy", "name": "Etsy", "source": "api", "environment": "listings", "secret": "ETSY_ACCESS_TOKEN", "steps": "Etsy Open API v3. Keystring and listing token in listings. A receipt-read token in tracker as ETSY_READONLY_ACCESS_TOKEN."},
    {"id": "ebay", "name": "eBay", "source": "api", "environment": "listings", "secret": "EBAY_CLIENT_SECRET", "steps": "eBay Sell APIs. App id and cert id in listings. A fulfillment and finances read token in tracker."},
    {"id": "tiktok-shop", "name": "TikTok Shop", "source": "api", "environment": "listings", "secret": "TIKTOK_SHOP_ACCESS_TOKEN", "steps": "TikTok Shop Open API partner app. Access token in listings. Order read stays in the tracker environment when you split the scopes."},
    {"id": "gumroad", "name": "Gumroad", "source": "api", "environment": "listings", "secret": "GUMROAD_ACCESS_TOKEN", "steps": "Gumroad API token. Listings token in listings. Sales token in tracker."},
    {"id": "stripe", "name": "Stripe", "source": "api", "environment": "payments", "secret": "STRIPE_SECRET_KEY", "steps": "Test-mode secret key and webhook secret stay on the payments agent only."},
    {"id": "paypal", "name": "PayPal", "source": "api", "environment": "tracker", "secret": "PAYPAL_CLIENT_SECRET", "steps": "PayPal REST app. Client id and secret in the tracker environment for transaction search."},
    {"id": "square", "name": "Square", "source": "api", "environment": "tracker", "secret": "SQUARE_ACCESS_TOKEN", "steps": "Square application access token in the tracker environment. Use the sandbox token for a demo."},
    {"id": "kofi", "name": "Ko-fi", "source": "webhook", "environment": "tracker", "secret": "KOFI_VERIFICATION_TOKEN", "steps": "Community. Ko-fi has no REST API. Copy the verification token into the tracker environment and point the webhook at /api/kofi."},
    {"id": "patreon", "name": "Patreon", "source": "api", "environment": "tracker", "secret": "PATREON_ACCESS_TOKEN", "steps": "Community. Patreon API v2 client. Campaigns and members scopes. Tokens stay in the tracker environment."},
    {"id": "youtube", "name": "YouTube", "source": "api", "environment": "social", "secret": "YOUTUBE_OAUTH_TOKEN", "steps": "Data API v3 for the channel and videos. Analytics API for views, estimatedMinutesWatched, and subscribersGained. The API key is YOUTUBE_API_KEY. Analytics needs YOUTUBE_OAUTH_TOKEN. There is no description-link-click metric; cardClicks and annotationClicks are the official click metrics. Description clicks are counted by tracked links on this desk."},
    {"id": "x", "name": "X", "source": "api", "environment": "social", "secret": "X_BEARER_TOKEN", "steps": "API v2. GET /2/users/by/username and GET /2/users/:id/tweets with public_metrics. App-only bearer token. Posting needs user-context OAuth and this desk does not call it. LOAR handles are @LOAR_FUN and @GotBagsofCrypto."},
    {"id": "tiktok", "name": "TikTok", "source": "api", "environment": "social", "secret": "TIKTOK_ACCESS_TOKEN", "steps": "Display API: GET /v2/user/info/ and POST /v2/video/list/. Follower counts need the user.info.stats scope. This is not TikTok Shop. Shop orders stay on the TikTok Shop connector."},
    {"id": "instagram", "name": "Instagram", "source": "api", "environment": "social", "secret": "META_ACCESS_TOKEN", "steps": "Instagram Graph API for a professional account. Personal accounts have no insights API, so those stay manual or CSV. The token is META_ACCESS_TOKEN in the social environment."},
    {"id": "facebook", "name": "Facebook", "source": "api", "environment": "social", "secret": "META_ACCESS_TOKEN", "steps": "Graph API for a Page: followers and published posts. Same META_ACCESS_TOKEN as Instagram. Page insights need pages_read_engagement."},
    {"id": "pinterest", "name": "Pinterest", "source": "api", "environment": "social", "secret": "PINTEREST_ACCESS_TOKEN", "steps": "API v5. GET /v5/user_account, GET /v5/pins, and GET /v5/pins/{pin_id}/analytics. OAuth token in the social environment."},
    {"id": "discord", "name": "Discord", "source": "api", "environment": "social", "secret": "DISCORD_BOT_TOKEN", "steps": "Official guild endpoint with with_counts=true returns approximate member and presence counts. It does not return top posts, so cadence and featured posts are manual or CSV. The bot token is not a user password."},
    {"id": "cults3d", "name": "Cults3D", "source": "api", "environment": "listings", "secret": "CULTS3D_API_KEY", "steps": "Create a Cults API key. GraphQL is https://cults3d.com/graphql. The key is in listings."},
    {"id": "myminifactory", "name": "MyMiniFactory", "source": "email", "environment": "listings", "secret": "MYMINIFACTORY_ACCESS_TOKEN", "steps": "API v2 covers objects and uploads only. Sales and payouts arrive by email. The OAuth token is in listings."},
    {"id": "printables", "name": "Printables", "source": "email", "environment": "tracker", "secret": "GMAIL_ACCESS_TOKEN", "steps": "No seller sales API. Connect read-only Gmail in the tracker environment."},
    {"id": "thangs", "name": "Thangs", "source": "email", "environment": "tracker", "secret": "GMAIL_ACCESS_TOKEN", "steps": "No seller sales API. Sale mail is parsed from Gmail."},
    {"id": "mercari", "name": "Mercari", "source": "email", "environment": "tracker", "secret": "GMAIL_ACCESS_TOKEN", "steps": "No official seller API for this desk. Sold mail is parsed from Gmail."},
    {"id": "unity", "name": "Unity Asset Store", "source": "email", "environment": "tracker", "secret": "GMAIL_ACCESS_TOKEN", "steps": "Publisher payout mail is parsed. There is no sales API wired here."},
    {"id": "creative-market", "name": "Creative Market", "source": "email", "environment": "tracker", "secret": "GMAIL_ACCESS_TOKEN", "steps": "No public sales API. Use sale mail or a CSV export."},
    {"id": "fab", "name": "Fab", "source": "email", "environment": "tracker", "secret": "GMAIL_ACCESS_TOKEN", "steps": "No seller sales API is wired. Use email or CSV."},
    {"id": "cgtrader", "name": "CGTrader", "source": "email", "environment": "tracker", "secret": "GMAIL_ACCESS_TOKEN", "steps": "The CGTrader REST API uploads models and lists purchases the user made. Seller earnings come from email."},
    {"id": "renderhub", "name": "RenderHub", "source": "manual", "environment": "tracker", "secret": "", "steps": "No connector. Enter payouts by hand or import a CSV."},
    {"id": "meta-ads", "name": "Meta ads", "source": "manual", "environment": "tracker", "secret": "", "steps": "Future connector. Enter ad spend by hand for now. Do not put an ads token in the ledger."},
    {"id": "google-ads", "name": "Google ads", "source": "manual", "environment": "tracker", "secret": "", "steps": "Future connector. Enter ad spend by hand for now."},
    {"id": "tiktok-ads", "name": "TikTok ads", "source": "manual", "environment": "tracker", "secret": "", "steps": "Future connector. Enter ad spend by hand for now. TikTok Shop orders are a separate API."},
)

_AMOUNT = re.compile(r"\$\s*(\d+\.\d{2})")
_MAIL_RULES = (
    ("printables", ("printables",), ("sale", "sold")),
    ("thangs", ("thangs",), ("purchase", "sold")),
    ("mercari", ("mercari",), ("sold",)),
    ("unity", ("unity asset store",), ("sale", "payout")),
    ("creative-market", ("creative market",), ("sale", "sold", "payout")),
    ("fab", ("fab",), ("sale", "sold", "payout")),
    ("cgtrader", ("cgtrader",), ("sold", "earnings", "payout")),
    ("myminifactory", ("myminifactory",), ("sale", "earned", "payout")),
)


class FixtureMailbox:
    """Stand-in for Gmail. The live mailbox is GmailMailbox, and it stays empty without a token."""

    def __init__(self, path: Path | None = None):
        self.path = path or Path(__file__).resolve().parent / "fixtures" / "mail.json"

    def messages(self) -> list[dict]:
        return json.loads(self.path.read_text(encoding="utf-8"))


class GmailMailbox:
    """Read-only Gmail list. Requires GMAIL_ACCESS_TOKEN in the tracker environment."""

    def __init__(self, token: str | None, http_get=None):
        self.token = token or ""
        self.http_get = http_get

    def messages(self) -> list[dict]:
        if not self.token or self.http_get is None:
            return []
        payload = self.http_get(GMAIL_LIST, self.token)
        return payload if isinstance(payload, list) else []


def parse_sale_email(message: dict) -> dict | None:
    text = f"{message.get('subject') or ''} {message.get('body') or ''}".lower()
    store_id = None
    kind = "sale"
    for candidate, names, verbs in _MAIL_RULES:
        if any(name in text for name in names) and any(verb in text for verb in verbs):
            store_id = candidate
            if "payout" in text and "sold" not in text and "sale" not in text and "earned" not in text:
                kind = "payout"
            break
    if not store_id:
        return None
    match = _AMOUNT.search(message.get("body") or "")
    amount = float(match.group(1)) if match else None
    message_id = str(message.get("id") or "").strip()
    if not message_id:
        return None
    return {
        "store_id": store_id,
        "type": kind,
        "amount": amount,
        "currency": "USD" if amount is not None else None,
        "fee": None,
        "timestamp": message.get("date") or "",
        "external_id": f"email:{message_id}",
        "source": "email",
        "title": str(message.get("subject") or "")[:240],
        "status": "parsed",
    }


def parse_mailbox(mailbox) -> list[dict]:
    events = []
    for message in mailbox.messages():
        event = parse_sale_email(message)
        if event:
            events.append(event)
    return events


def accept_kofi(body: str, token: str) -> dict | None:
    """Map a Ko-fi webhook. The verification token is compared and never returned."""
    import hmac

    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    given = str(payload.get("verification_token") or "")
    if not token or not given or not hmac.compare_digest(given, token):
        return None
    kind = {"Donation": "tip", "Subscription": "membership", "Shop Order": "sale", "Commission": "sale"}.get(
        str(payload.get("type") or "")
    )
    if not kind:
        return None
    external = str(payload.get("kofi_transaction_id") or payload.get("message_id") or "").strip()
    if not external:
        return None
    try:
        amount = round(float(payload.get("amount")), 2)
    except (TypeError, ValueError):
        amount = None
    return {
        "store_id": "kofi",
        "type": kind,
        "amount": amount,
        "currency": str(payload.get("currency") or "USD")[:8],
        "fee": None,
        "timestamp": str(payload.get("timestamp") or ""),
        "external_id": f"kofi:{external}",
        "source": "webhook",
        "title": str(payload.get("type") or "Ko-fi")[:240],
        "status": "paid",
    }


def import_csv(text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text))
    events = []
    for row in reader:
        kind = (row.get("type") or "").strip()
        source = (row.get("source") or "csv").strip()
        if kind not in TYPES or source not in SOURCES:
            continue
        title = (row.get("title") or "").lstrip("=+")[:240]
        events.append(
            {
                "store_id": (row.get("store_id") or "").strip(),
                "type": kind,
                "amount": row.get("amount") or None,
                "currency": (row.get("currency") or "").strip() or None,
                "fee": row.get("fee") or None,
                "timestamp": (row.get("timestamp") or "").strip(),
                "external_id": (row.get("external_id") or "").strip(),
                "source": source,
                "title": title,
                "status": (row.get("status") or "").strip(),
            }
        )
    return events


def api_request(store_id: str, env: dict) -> dict | None:
    """The HTTP call a live sync would make. None means the token is not in this environment."""
    if store_id == "etsy" and env.get("ETSY_READONLY_ACCESS_TOKEN") and env.get("ETSY_SHOP_ID"):
        return {"url": ETSY_RECEIPTS.format(shop_id=env["ETSY_SHOP_ID"]), "auth": "bearer"}
    if store_id == "ebay" and env.get("EBAY_READONLY_ACCESS_TOKEN"):
        return {"url": EBAY_ORDERS, "auth": "bearer"}
    if store_id == "gumroad" and env.get("GUMROAD_READONLY_ACCESS_TOKEN"):
        return {"url": GUMROAD_SALES, "auth": "bearer"}
    if store_id == "patreon" and env.get("PATREON_ACCESS_TOKEN"):
        return {"url": PATREON_CAMPAIGNS, "auth": "bearer"}
    if store_id == "cults3d" and env.get("CULTS3D_API_KEY"):
        return {"url": CULTS_GRAPHQL, "auth": "basic"}
    if store_id == "myminifactory" and env.get("MYMINIFACTORY_ACCESS_TOKEN"):
        user = env.get("MYMINIFACTORY_USERNAME") or "LOAR"
        return {"url": MMF_OBJECTS.format(username=user), "auth": "bearer"}
    return None
