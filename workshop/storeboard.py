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
from workshop.ledger import connect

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
    count = payload.get("count")
    if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
        return count
    return None


def _default_fetch(url: str, headers: dict) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=4) as response:
            return response.status, response.read(200_000)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(20_000)


def live_product_count(platform_id: str, secret: str) -> int | None:
    spec = _live_spec(platform_id, secret)
    if spec is None:
        return None
    url, headers = spec
    fetch = _fetch or _default_fetch
    try:
        status, body = fetch(url, headers)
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


def _products(store_id: str, platform_id: str, secret_name: str, linked: bool) -> dict:
    if linked:
        count = live_product_count(platform_id, _secret_value(secret_name))
        if count is None:
            return {"products": None, "products_label": "not connected", "count_source": "live"}
        return {"products": count, "products_label": str(count), "count_source": "live"}
    saved = _snapshot_counts().get(store_id)
    if saved is None:
        return {"products": None, "products_label": "not connected", "count_source": "none"}
    return {"products": saved, "products_label": str(saved), "count_source": "saved snapshot"}


def board() -> dict:
    from workshop.stores import load_stores

    platforms = _platforms()
    with connect() as conn:
        added = _added(conn)
        hidden = _hidden(conn)
    rows = []
    for store in load_stores():
        if store["id"] in hidden:
            continue
        platform = platforms.get(store["id"])
        connection, secret_name, linked = _connection(platform, added=False)
        item = {
            "id": store["id"],
            "name": store["platform"],
            "platform_id": store["id"],
            "url": store.get("url"),
            "connection": connection,
            "secret_name": secret_name,
            "added": False,
            "removable": True,
        }
        item.update(_products(store["id"], store["id"], secret_name, linked))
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
        item.update(_products(store["id"], store["platform_id"], secret_name, linked))
        rows.append(item)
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


def overview() -> dict:
    """Headline numbers for the owner. Missing totals stay 'not connected'."""
    links = board()
    counts = [row["products"] for row in links["connections"] if isinstance(row["products"], int)]
    complete = bool(links["connections"]) and len(counts) == len(links["connections"])
    if complete:
        products = {"available": True, "label": str(sum(counts)), "source": "saved snapshot"}
        if any(row["count_source"] == "live" for row in links["connections"]):
            products["source"] = "live"
    else:
        products = {"available": False, "label": "not connected", "source": "none"}
    from datetime import datetime, timezone

    from workshop.ledger import query
    from workshop.realdata import real_dashboard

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
    dash = real_dashboard(include_personal=False)
    audience = dash["totals"]["audience"]
    views = dash["totals"]["views"]
    youtube = [
        unit
        for unit in dash["units"]
        if unit["platform"] == "YouTube" and not unit["personal"] and unit["audience"]["available"]
    ]
    return {
        "linked_count": links["linked_count"],
        "products": products,
        "sales_month": sales,
        "recent_sales": recent,
        "social": {
            "source": "Saved public snapshot, 12 Dec 2026" if audience["available"] or views["available"] else "none",
            "followers": audience["value"] if audience["available"] else None,
            "followers_label": str(audience["value"]) if audience["available"] else "not connected",
            "views": views["value"] if views["available"] else None,
            "views_label": str(views["value"]) if views["available"] else "not connected",
            "youtube_label": str(youtube[0]["audience"]["value"]) if youtube else "not connected",
            "weekly": [],
        },
        "connections": links["connections"],
    }
