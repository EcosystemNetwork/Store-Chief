"""Catalog adapters.

`FakeStoreCatalog` is the workshop source. `ShopifyCatalog` is the swap point for
a real store: same `list_products()` shape, different credentials and host.
The sourcing agent is the only process that should construct these with a secret.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path

from workshop.config import FAKESTORE_PRODUCTS_URL, SHOPIFY_API_VERSION

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "products.json"
SHOPIFY_DOMAIN = re.compile(r"^[a-z0-9][a-z0-9\-]{0,60}\.myshopify\.com$")
_TAG = re.compile(r"<[^>]+>")


class CatalogError(RuntimeError):
    pass


def normalize_product(item: dict) -> dict | None:
    try:
        title = " ".join(str(item["title"]).split())
        price = round(float(item["price"]), 2)
        if not title or price < 0 or price > 100_000:
            return None
        rating = item.get("rating") or {}
        if isinstance(rating, dict):
            rate = float(rating.get("rate") or 0)
            count = int(rating.get("count") or 0)
        else:
            rate, count = float(rating or 0), 0
        image = str(item.get("image") or "")
        if not image.startswith("https://") or any(ch in image for ch in ' "\'<>'):
            image = ""
        return {
            "id": str(int(item["id"])),
            "title": title[:180],
            "description": " ".join(str(item.get("description") or "").split())[:1200],
            "category": str(item.get("category") or "general")[:80],
            "price": price,
            "image": image,
            "rating": round(rate, 2),
            "rating_count": max(0, count),
        }
    except (KeyError, TypeError, ValueError):
        return None


def load_fixture(path: Path | None = None) -> list[dict]:
    fixture = path or FIXTURE_PATH
    raw = json.loads(fixture.read_text(encoding="utf-8"))
    products = []
    for item in raw:
        product = normalize_product(item)
        if product:
            products.append(product)
    if not products:
        raise CatalogError("Catalog fixture is empty")
    return products


def _request_json(url: str, headers: dict[str, str], timeout: float = 6) -> dict | list:
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_fakestore(api_key: str | None = None, timeout: float = 6) -> list[dict]:
    """Fetch https://fakestoreapi.com/products. The key is optional and never logged."""
    headers = {"Accept": "application/json", "User-Agent": "store-chief/0.1"}
    if api_key and api_key.isascii():
        headers["Authorization"] = f"Bearer {api_key}"
    payload = _request_json(FAKESTORE_PRODUCTS_URL, headers, timeout=timeout)
    if not isinstance(payload, list):
        raise CatalogError("Fake Store returned an unexpected payload")
    products = [product for item in payload if (product := normalize_product(item))]
    if not products:
        raise CatalogError("Fake Store returned no products")
    return products


def shopify_products_url(domain: str) -> str:
    host = domain.strip().lower()
    if host.startswith("https://"):
        host = host[len("https://") :]
    host = host.strip("/")
    if not SHOPIFY_DOMAIN.fullmatch(host):
        raise CatalogError("Shopify domain must look like your-store.myshopify.com")
    return f"https://{host}/admin/api/{SHOPIFY_API_VERSION}/products.json?limit=50"


def normalize_shopify_payload(payload: dict) -> list[dict]:
    products = []
    for item in payload.get("products") or []:
        variants = item.get("variants") or []
        if not variants:
            continue
        image = item.get("image") or {}
        src = image.get("src") if isinstance(image, dict) else ""
        description = _TAG.sub(" ", str(item.get("body_html") or ""))
        product = normalize_product(
            {
                "id": item.get("id"),
                "title": item.get("title"),
                "price": variants[0].get("price"),
                "description": description,
                "category": item.get("product_type") or "general",
                "image": src or "",
                "rating": {"rate": 0, "count": 0},
            }
        )
        if product:
            products.append(product)
    return products


def fetch_shopify(domain: str, token: str, timeout: float = 8) -> list[dict]:
    if not token:
        raise CatalogError("SHOPIFY_ADMIN_TOKEN is not provisioned for the sourcing agent")
    url = shopify_products_url(domain)
    headers = {
        "Accept": "application/json",
        "User-Agent": "store-chief/0.1",
        "X-Shopify-Access-Token": token,
    }
    payload = _request_json(url, headers, timeout=timeout)
    if not isinstance(payload, dict):
        raise CatalogError("Shopify returned an unexpected payload")
    products = normalize_shopify_payload(payload)
    if not products:
        raise CatalogError("Shopify returned no products")
    return products


def load_loar_products() -> list[dict]:
    from workshop.stores import load_catalog as load_loar

    return load_loar()


def load_catalog(source: str, api_key: str | None = None, shopify_domain: str | None = None, shopify_token: str | None = None) -> tuple[list[dict], str]:
    """Return (products, source_label). `auto` tries Fake Store, then the fixture."""
    chosen = source or "auto"
    if chosen == "loar":
        return load_loar_products(), "loar"
    if chosen == "shopify":
        products = fetch_shopify(shopify_domain or "", shopify_token or "")
        return products, "shopify"
    if chosen == "fixture":
        return load_fixture(), "fixture"
    if chosen == "fakestore":
        return fetch_fakestore(api_key), "fakestore"
    if chosen != "auto":
        raise CatalogError(f"Unknown catalog source {chosen}")
    try:
        return fetch_fakestore(api_key), "fakestore"
    except (CatalogError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return load_fixture(), "fixture (Fake Store API unreachable)"
