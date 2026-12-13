"""Linked stores for the owner desk.

Product counts come from a live platform response when that platform's secret
is set, and from the saved LOAR snapshot otherwise. A missing number stays
missing. Secret values are never stored or returned.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlparse

from workshop.connectors import PLATFORMS
from workshop.deskdb import connect

_NAME = re.compile(r"^[\w][\w .&+'’-]{0,79}$", re.UNICODE)
_SLUG = re.compile(r"^[a-z0-9-]{1,40}$")
_FORBIDDEN_FIELDS = {"token", "api_key", "secret", "password", "access_token", "key"}
_SNAPSHOT = None
_fetch = None


class StoreInputError(ValueError):
    pass


def set_fetch_for_tests(fetch) -> None:
    global _fetch
    _fetch = fetch


def reset_for_tests() -> None:
    global _fetch
    _fetch = None


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ensure(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS added_stores (
          id TEXT PRIMARY KEY,
          name TEXT NOT NULL,
          platform_id TEXT NOT NULL,
          url TEXT NOT NULL,
          created TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS hidden_stores (
          id TEXT PRIMARY KEY
        );
        """
    )


def _platforms() -> dict[str, dict]:
    return {item["id"]: item for item in PLATFORMS}


def platform_choices() -> list[dict]:
    rows = []
    for item in PLATFORMS:
        if item["source"] != "api":
            continue
        rows.append(
            {
                "id": item["id"],
                "name": item["name"],
                "needs_key": bool(item.get("secret")),
                "secret_name": item.get("secret") or "",
            }
        )
    rows.append(
        {
            "id": "other",
            "name": "Other / tracked by email",
            "needs_key": False,
            "secret_name": "",
        }
    )
    return rows


def _secret_value(name: str) -> str:
    if not name:
        return ""
    value = (os.environ.get(name) or "").strip()
    if len(value) < 8 or value.startswith("wksec_"):
        return ""
    return value


def _snapshot_counts() -> dict[str, int | None]:
    global _SNAPSHOT
    if _SNAPSHOT is None:
        from pathlib import Path

        path = Path(__file__).resolve().parent / "data" / "loar_units.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        counts: dict[str, int | None] = {}
        aliases = {"creative_market": "creative-market", "unity_asset_store": "unity"}
        for row in payload.get("units") or []:
            unit_id = str(row.get("unit_id") or "")
            store_id = aliases.get(unit_id, unit_id)
            value = row.get("listings_or_products")
            counts[store_id] = value if isinstance(value, int) and value >= 0 else None
        _SNAPSHOT = counts
    return _SNAPSHOT


def _live_spec(platform_id: str, secret: str) -> tuple[str, dict] | None:
    if platform_id == "etsy":
        shop = (os.environ.get("ETSY_SHOP_ID") or "").strip()
        key = (os.environ.get("ETSY_KEYSTRING") or "").strip()
        if not shop or not key or key.startswith("wksec_"):
            return None
        return (
            f"https://openapi.etsy.com/v3/application/shops/{shop}/listings/active?limit=1",
            {"Authorization": f"Bearer {secret}", "x-api-key": key},
        )
    if platform_id == "gumroad":
        return ("https://api.gumroad.com/v2/products", {"Authorization": f"Bearer {secret}"})
    if platform_id == "shopify":
        domain = (os.environ.get("SHOPIFY_STORE_DOMAIN") or "").strip().strip("/")
        if not domain or "/" in domain or " " in domain:
            return None
        return (
            f"https://{domain}/admin/api/2024-10/products/count.json",
            {"X-Shopify-Access-Token": secret},
        )
    if platform_id == "cults3d":
        from workshop.config import CULTS3D_USERNAME
        import base64

        token = base64.b64encode(f"{CULTS3D_USERNAME}:{secret}".encode()).decode()
        return (
            "https://cults3d.com/graphql",
            {"Authorization": f"Basic {token}", "Content-Type": "application/json"},
            json.dumps({"query": "{ myself { nick creationsBatch(limit: 1) { total } } }"}),
        )
    if platform_id == "myminifactory":
        from workshop.config import CULTS3D_USERNAME, MYMINIFACTORY_CLIENT_ID

        return (
            f"https://www.myminifactory.com/api/v2/users/{CULTS3D_USERNAME}/objects?per_page=1&client_id={MYMINIFACTORY_CLIENT_ID}",
            {"Authorization": f"Bearer {secret}"},
        )
    if platform_id == "patreon":
        os.environ.get("PATREON_CLIENT_ID")
        os.environ.get("PATREON_CLIENT_SECRET")
        return (
            "https://www.patreon.com/api/oauth2/v2/campaigns?fields%5Bcampaign%5D=creation_count",
            {"Authorization": f"Bearer {secret}"},
        )
    return None


def _parse_count(platform_id: str, body: bytes) -> int | None:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    if platform_id == "gumroad":
        products = payload.get("products")
        if payload.get("success") is True and isinstance(products, list):
            return len(products)
        return None
    if platform_id == "cults3d":
        myself = payload.get("data", {}).get("myself") if isinstance(payload.get("data"), dict) else None
        batch = myself.get("creationsBatch") if isinstance(myself, dict) else None
        total = batch.get("total") if isinstance(batch, dict) else None
        if isinstance(total, int) and not isinstance(total, bool) and total >= 0:
            return total
        return None
    if platform_id == "patreon":
        data = payload.get("data")
        if isinstance(data, list) and data and isinstance(data[0], dict):
            attributes = data[0].get("attributes") if isinstance(data[0].get("attributes"), dict) else {}
            total = attributes.get("creation_count")
            if isinstance(total, int) and not isinstance(total, bool) and total >= 0:
                return total
        return None
    if platform_id == "myminifactory":
        total = payload.get("total_count")
        if isinstance(total, int) and not isinstance(total, bool) and total >= 0:
            return total
        return None
    count = payload.get("count")
    if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
        return count
    return None


def _default_fetch(url: str, headers: dict, body: str | None = None) -> tuple[int, bytes]:
    data = body.encode() if isinstance(body, str) else None
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=4) as response:
            return response.status, response.read(200_000)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(20_000)


def live_product_count(platform_id: str, secret: str) -> int | None:
    spec = _live_spec(platform_id, secret)
    if spec is None:
        return None
    url, headers = spec[0], spec[1]
    extra = spec[2] if len(spec) > 2 else None
    fetch = _fetch or _default_fetch
    try:
        status, body = fetch(url, headers, extra) if extra is not None else fetch(url, headers)
    except Exception:
        return None
    if status != 200:
        return None
    return _parse_count(platform_id, body)


def _added(conn) -> list[dict]:
    _ensure(conn)
    rows = conn.execute("SELECT * FROM added_stores ORDER BY created, id").fetchall()
    return [dict(row) for row in rows]


def _hidden(conn) -> set[str]:
    _ensure(conn)
    return {row["id"] for row in conn.execute("SELECT id FROM hidden_stores").fetchall()}


def _connection(platform: dict | None, added: bool) -> tuple[str, str, bool]:
    if platform is None or platform.get("id") == "other":
        return "tracked by email", "", False
    source = platform.get("source")
    secret_name = platform.get("secret") or ""
    if source == "email":
        return "tracked by email", secret_name, False
    ready = bool(_secret_value(secret_name))
    if ready:
        return "linked", secret_name, True
    if added and secret_name:
        return "waiting for key", secret_name, False
    return "not linked", secret_name, False


_SELLER_SHOPS = {
    "cults3d",
    "printables",
    "thangs",
    "cgtrader",
    "myminifactory",
    "kofi",
    "mercari",
    "unity",
    "patreon",
    "etsy",
    "creative-market",
    "fab",
    "renderhub",
    "ebay",
    "gumroad",
}
_UNIT_STORE = {"creative_market": "creative-market", "unity_asset_store": "unity"}


def _units() -> dict[str, dict]:
    from workshop.deskdb import load_units

    return {str(row.get("unit_id") or ""): row for row in load_units()}


def _unit_for(store_id: str) -> dict | None:
    units = _units()
    if store_id in units:
        return units[store_id]
    for unit_id, mapped in _UNIT_STORE.items():
        if mapped == store_id:
            return units.get(unit_id)
    return None


def _num_label(value) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return "not connected"


def _shop_empty() -> dict:
    return {
        "products": 0,
        "products_label": "0",
        "count_source": "saved snapshot",
        "empty_state": "No products yet",
    }


def _products(store_id: str, platform_id: str, secret_name: str, linked: bool, shop: bool) -> dict:
    if linked:
        count = live_product_count(platform_id, _secret_value(secret_name))
        if isinstance(count, int):
            state = "No products yet" if count == 0 else ""
            return {"products": count, "products_label": str(count), "count_source": "live", "empty_state": state}
    saved = _snapshot_counts().get(store_id)
    if isinstance(saved, int):
        return {
            "products": saved,
            "products_label": str(saved),
            "count_source": "saved snapshot",
            "empty_state": "No products yet" if saved == 0 else "",
        }
    if shop:
        return _shop_empty()
    return {"products": None, "products_label": "not connected", "count_source": "none", "empty_state": ""}


def _facts(store_id: str, blockers: list[str]) -> dict:
    unit = _unit_for(store_id) or {}
    steps = [step for step in blockers if step and "No products listed" not in step]
    needs = unit.get("needs_login_or_api_for") or ""
    next_step = steps[0] if steps else (needs or "")
    url = unit.get("url")
    return {
        "handle": unit.get("handle") or "",
        "profile_url": url if isinstance(url, str) and url.startswith("https://") else "",
        "status": unit.get("status") or "",
        "followers_label": _num_label(unit.get("followers_or_subscribers")),
        "views_label": _num_label(unit.get("views")),
        "posts_label": _num_label(unit.get("posts_or_videos")),
        "next_step": next_step,
        "personal": "owner" in str(unit.get("type") or "").lower(),
        "unit_type": str(unit.get("type") or ""),
        "last_activity": unit.get("last_activity") or "not connected",
        "notes": unit.get("notes") or "",
    }


def board() -> dict:
    from workshop.deskdb import load_sellers

    platforms = _platforms()
    with connect() as conn:
        added = _added(conn)
        hidden = _hidden(conn)
    rows = []
    for store in load_sellers():
        if store["id"] in hidden:
            continue
        platform = platforms.get(store["id"])
        connection, secret_name, linked = _connection(platform, added=False)
        shop = store["id"] in _SELLER_SHOPS
        item = {
            "id": store["id"],
            "name": store["platform"],
            "platform_id": store["id"],
            "url": store.get("url"),
            "connection": connection,
            "secret_name": secret_name,
            "added": False,
            "removable": True,
            "kind": "parked" if store.get("status") == "parked" else ("shop" if shop else "other"),
        }
        item.update(_products(store["id"], store["id"], secret_name, linked, shop))
        item.update(_facts(store["id"], list(store.get("blockers") or [])))
        if item["profile_url"]:
            item["url"] = item["profile_url"]
        rows.append(item)
    for store in added:
        if store["id"] in hidden:
            continue
        platform = None if store["platform_id"] == "other" else platforms.get(store["platform_id"])
        connection, secret_name, linked = _connection(platform, added=True)
        item = {
            "id": store["id"],
            "name": store["name"],
            "platform_id": store["platform_id"],
            "url": store["url"],
            "connection": connection,
            "secret_name": secret_name,
            "added": True,
            "removable": True,
        }
        item.update(_products(store["id"], store["platform_id"], secret_name, linked, shop=False))
        item.update({"handle": "", "profile_url": store["url"], "status": "", "followers_label": "not connected", "views_label": "not connected", "posts_label": "not connected", "next_step": "", "personal": False, "kind": "added", "empty_state": item.get("empty_state") or ""})
        rows.append(item)
    seen = {row["id"] for row in rows}
    for unit_id, unit in _units().items():
        store_id = _UNIT_STORE.get(unit_id, unit_id)
        if store_id in seen or unit_id in seen:
            continue
        rows.append(
            {
                "id": unit_id,
                "name": unit.get("platform") or unit_id,
                "platform_id": unit_id,
                "url": unit.get("url") or "",
                "profile_url": unit.get("url") if str(unit.get("url") or "").startswith("https://") else "",
                "handle": unit.get("handle") or "",
                "status": unit.get("status") or "",
                "connection": "not linked",
                "secret_name": "",
                "added": False,
                "removable": False,
                "kind": "unit",
                "products": None,
                "products_label": "not connected",
                "count_source": "none",
                "empty_state": "",
                "followers_label": _num_label(unit.get("followers_or_subscribers")),
                "views_label": _num_label(unit.get("views")),
                "posts_label": _num_label(unit.get("posts_or_videos")),
                "next_step": unit.get("needs_login_or_api_for") or "",
                "personal": "owner" in str(unit.get("type") or "").lower(),
                "unit_type": str(unit.get("type") or ""),
            }
        )
    linked_count = sum(1 for row in rows if row["connection"] == "linked")
    return {"linked_count": linked_count, "platforms": platform_choices(), "connections": rows}


def _clean_name(value: object) -> str:
    if not isinstance(value, str):
        raise StoreInputError("Enter a store name")
    name = " ".join(value.split())
    if not _NAME.fullmatch(name):
        raise StoreInputError("Enter a store name using letters, numbers, and spaces")
    return name


def _clean_url(value: object) -> str:
    if not isinstance(value, str):
        raise StoreInputError("Enter an https store URL")
    url = value.strip()
    if len(url) > 200 or any(ch.isspace() for ch in url):
        raise StoreInputError("Enter an https store URL")
    parsed = urlparse(url)
    host = parsed.hostname or ""
    if parsed.scheme != "https" or not host or host.lower() == "localhost" or ".." in host:
        raise StoreInputError("Enter an https store URL")
    return url


def _slug(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32] or "store"
    candidate = base
    number = 2
    while candidate in taken or not _SLUG.fullmatch(candidate):
        suffix = f"-{number}"
        candidate = (base[: 40 - len(suffix)] + suffix).strip("-")
        number += 1
        if number > 50:
            raise StoreInputError("Choose a different store name")
    return candidate


def add_store(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise StoreInputError("Enter a store name, platform, and https URL")
    if _FORBIDDEN_FIELDS.intersection(payload):
        raise StoreInputError("Don't put an API key in this form")
    choices = {item["id"]: item for item in platform_choices()}
    platform_id = payload.get("platform_id")
    if platform_id not in choices:
        raise StoreInputError("Pick a platform from the list")
    name = _clean_name(payload.get("name"))
    url = _clean_url(payload.get("url"))
    from workshop.stores import load_stores

    with connect() as conn:
        taken = {store["id"] for store in load_stores()}
        taken.update(row["id"] for row in _added(conn))
        store_id = _slug(name, taken)
        _ensure(conn)
        conn.execute(
            "INSERT INTO added_stores (id, name, platform_id, url, created) VALUES (?, ?, ?, ?, ?)",
            (store_id, name, platform_id, url, _now()),
        )
    return board()


def remove_store(store_id: str, confirm: bool) -> dict:
    if not isinstance(store_id, str) or not _SLUG.fullmatch(store_id):
        raise StoreInputError("Unknown store")
    if confirm is not True:
        raise StoreInputError("Confirm the removal")
    from workshop.stores import load_stores

    catalog = {store["id"] for store in load_stores()}
    with connect() as conn:
        _ensure(conn)
        added = conn.execute("SELECT id FROM added_stores WHERE id = ?", (store_id,)).fetchone()
        if added is None and store_id not in catalog:
            raise StoreInputError("Unknown store")
        if added is not None:
            conn.execute("DELETE FROM added_stores WHERE id = ?", (store_id,))
        conn.execute("INSERT OR IGNORE INTO hidden_stores (id) VALUES (?)", (store_id,))
    return board()


def _public_row(row: dict) -> bool:
    unit_type = str(row.get("unit_type") or "")
    if "personal" in unit_type.lower():
        return False
    handle = str(row.get("handle") or "").lower()
    if "gotbagsofcrypto" in handle or "ericnans" in handle:
        return False
    return True


def public_overview(payload: dict) -> dict:
    """Showcase fields only. Personal accounts and sales stay out."""
    social = dict(payload.get("social") or {})
    social["accounts"] = [row for row in social.get("accounts") or [] if _public_row(row)]
    social["weekly"] = []
    return {
        "linked_count": payload.get("linked_count", 0),
        "products": payload.get("products") or {"available": False, "label": "not connected", "source": "none"},
        "sales_month": {"available": False, "label": "not connected", "source": "none"},
        "recent_sales": [],
        "social": social,
        "connections": [row for row in payload.get("connections") or [] if _public_row(row)],
    }


def public_board(payload: dict) -> dict:
    item = dict(payload)
    item["connections"] = [row for row in payload.get("connections") or [] if _public_row(row)]
    return item


def overview() -> dict:
    """Headline numbers for the owner. Missing totals stay 'not connected'."""
    links = board()
    shops = [row for row in links["connections"] if row.get("kind") == "shop"]
    counts = [row["products"] for row in shops if isinstance(row["products"], int)]
    if shops and len(counts) == len(shops):
        products = {"available": True, "label": str(sum(counts)), "source": "saved snapshot"}
        if any(row.get("count_source") == "live" for row in shops):
            products["source"] = "live"
    else:
        products = {"available": False, "label": "not connected", "source": "none"}
    from datetime import datetime, timezone

    from workshop.ledger import query

    month = datetime.now(timezone.utc).strftime("%Y-%m")
    rows = query(workspace_id="loar", since=f"{month}-01", limit=500)
    live_sources = {"api", "webhook", "email", "csv"}
    sales_rows = [
        row
        for row in rows
        if row.get("source") in live_sources
        and row.get("type") in {"sale", "tip", "membership"}
        and row.get("amount") is not None
    ]
    if sales_rows:
        total = round(sum(float(row["amount"]) for row in sales_rows), 2)
        sales = {"available": True, "label": f"${total:,.2f}", "source": "ledger"}
    else:
        sales = {"available": False, "label": "not connected", "source": "none"}
    recent = [
        {
            "title": row.get("title") or "Sale",
            "store": row.get("store_id") or "",
            "amount": row.get("amount"),
            "at": row.get("timestamp") or "",
        }
        for row in sales_rows[:8]
    ]
    units = list(_units().values())

    def _personal(unit: dict) -> bool:
        return "owner" in str(unit.get("type") or "").lower()

    def _as_int(value):
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        return None

    follower_values = [
        _as_int(unit.get("followers_or_subscribers"))
        for unit in units
        if not _personal(unit) and _as_int(unit.get("followers_or_subscribers")) is not None
    ]
    view_values = [
        _as_int(unit.get("views")) for unit in units if not _personal(unit) and _as_int(unit.get("views")) is not None
    ]
    youtube = [
        unit
        for unit in units
        if unit.get("platform") == "YouTube" and not _personal(unit) and _as_int(unit.get("followers_or_subscribers")) is not None
    ]
    accounts = []
    for unit in units:
        accounts.append(
            {
                "name": unit.get("platform") or "",
                "handle": unit.get("handle") or "",
                "followers": _num_label(unit.get("followers_or_subscribers")),
                "posts": _num_label(unit.get("posts_or_videos")),
                "listings": _num_label(unit.get("listings_or_products")),
                "views": _num_label(unit.get("views")),
                "last_activity": unit.get("last_activity") or "not connected",
                "personal": _personal(unit),
                "unit_type": str(unit.get("type") or ""),
            }
        )
    return {
        "linked_count": links["linked_count"],
        "products": products,
        "sales_month": sales,
        "recent_sales": recent,
        "social": {
            "source": "Saved public snapshot, 12 Dec 2026" if follower_values or view_values else "none",
            "followers": sum(follower_values) if follower_values else None,
            "followers_label": str(sum(follower_values)) if follower_values else "not connected",
            "views": sum(view_values) if view_values else None,
            "views_label": str(sum(view_values)) if view_values else "not connected",
            "youtube_label": str(_as_int(youtube[0].get("followers_or_subscribers"))) if youtube else "not connected",
            "weekly": [],
            "accounts": accounts,
        },
        "connections": links["connections"],
    }
