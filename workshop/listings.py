"""Draft listing packs. These are paste-ready text. Nothing is posted."""

from __future__ import annotations

from workshop.stores import get_store, load_brand, load_catalog, load_stores

_PRINT_IDS = {"cults3d", "printables", "thangs", "myminifactory", "etsy", "mercari", "ebay"}
_NO_BANNER = {"cults3d", "printables"}
_PRICE_NOTES = {
    "printables": "Printables has a $5 minimum. This draft is $8.00, which clears it.",
    "patreon": "Draft monthly tier at $5. The page is unpublished, so this is not a live tier.",
    "kofi": "Draft shop item at $5, or pay-what-you-want. Payouts are not connected.",
    "myminifactory": "Selling needs a creator plan at $9.99 a month or more, plus a wallet.",
}


def _product(sku_id: str | None) -> dict | None:
    if not sku_id:
        return None
    for product in load_catalog():
        if str(product["id"]) == str(sku_id):
            return product
    return None


def _images(store: dict, brand: dict) -> list[dict]:
    if store["status"] == "parked":
        return []
    assets = brand["assets"]
    slots = [
        {
            "role": "Square avatar",
            "file": assets["avatar"]["file"],
            "width": assets["avatar"]["width"],
            "height": assets["avatar"]["height"],
            "note": "Brand mark, 1000 by 1000. It is not a photo of a product.",
        }
    ]
    if store["id"] not in _NO_BANNER:
        slots.append(
            {
                "role": "Wide banner",
                "file": assets["banner"]["file"],
                "width": assets["banner"]["width"],
                "height": assets["banner"]["height"],
                "note": "Brand banner, 1600 by 400.",
            }
        )
    else:
        slots.append(
            {
                "role": "Banner",
                "file": assets["banner"]["file"],
                "width": assets["banner"]["width"],
                "height": assets["banner"]["height"],
                "note": "This platform has no banner field. Do not expect the 1600 by 400 banner to have a slot.",
            }
        )
    slots.append(
        {
            "role": "Wordmark",
            "file": assets["logo"]["file"],
            "width": assets["logo"]["width"],
            "height": assets["logo"]["height"],
            "note": "Logo lockup, 860 by 118. Too short to use as a listing photo.",
        }
    )
    if store["id"] == "etsy":
        slots.append(
            {
                "role": "Etsy listing photo",
                "file": None,
                "width": 2000,
                "height": 2000,
                "note": "Etsy recommends at least 2000 pixels on the shortest side. Export a product render. The avatar is only 1000 by 1000.",
            }
        )
    if store["id"] == "thangs":
        slots.append(
            {
                "role": "Thangs banner",
                "file": assets["banner"]["file"],
                "width": 1600,
                "height": 400,
                "note": "The banner has been resetting on reload. Re-check it after a refresh before relying on it.",
            }
        )
    return slots


def _description(store: dict, brand: dict, product: dict) -> str:
    opening = brand["etsy_announcement"] if store["id"] == "etsy" else brand["bios"]["medium"]
    return (
        f"{opening}\n\n{brand['niche']}\n\n{product['pitch']}\n\n"
        f"{brand['tagline']} Explore LOAR at {brand['website']}."
    )


def draft_listing(store: dict, brand: dict | None = None) -> dict:
    brand = brand or load_brand()
    product = _product(store.get("sku_id"))
    warning = brand["sell_block"] + " This pack is a draft. Nothing has been posted."
    if store["status"] == "parked" or not store.get("sku_id"):
        if store["status"] == "parked":
            warning = store["blockers"][0] + " Do not prepare a listing for this program."
        else:
            warning = "Store Chief is the home store. This channel is optional and not connected. There is no listing to paste."
        return {
            "draft": True,
            "posted": False,
            "paste_ready": False,
            "title": "",
            "description": "",
            "tags": [],
            "price": None,
            "currency": "USD",
            "price_note": "",
            "warning": warning,
            "images": [],
            "branding": store.get("branding") or "",
        }
    if not product:
        raise KeyError(f"Store {store['id']} has no draft product")
    price = float(product["price"])
    if store["id"] == "printables":
        price = max(price, 5.0)
    return {
        "draft": True,
        "posted": False,
        "paste_ready": True,
        "title": product["title"],
        "description": _description(store, brand, product),
        "tags": list(brand["tags"]),
        "price": price,
        "currency": "USD",
        "price_note": _PRICE_NOTES.get(store["id"], "Draft price for a digital file. Not a live price."),
        "warning": warning,
        "images": _images(store, brand),
        "branding": store.get("branding") or "",
        "sku_id": str(product["id"]),
    }


def research_summary(store: dict, brand: dict | None = None) -> str:
    brand = brand or load_brand()
    blockers = "; ".join(store.get("blockers") or [])
    return (
        f"LOAR is an AI cinematic universe studio. {brand['niche']} "
        f"Customers are {brand['audience']} "
        f"This note is for {store['platform']} ({store['status']}). "
        f"Still blocking a sale: {blockers}. {brand['sell_block']}"
    )


def store_brief(store_id: str) -> str:
    store = get_store(store_id)
    if store["status"] == "parked" or not store.get("sku_id"):
        return f"LOAR sells from Store Chief, not from a new shop on {store['platform']}"
    kind = "a 3D printable mini" if store_id in _PRINT_IDS or store.get("sku_id") == "201" else "a game asset"
    if store.get("sku_id") == "203":
        kind = "a studio download"
    return f"LOAR draft {kind} for {store['platform']}"


def listings_for_all() -> list[dict]:
    brand = load_brand()
    packed = []
    for store in load_stores():
        packed.append({"id": store["id"], "platform": store["platform"], "listing": draft_listing(store, brand)})
    return packed
