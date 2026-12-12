"""LOAR's own shop: catalog, cart math, orders, and expiring downloads.

Demo checkout records an order and does not charge a card. Stripe is called
only by the payments agent, and only outside demo mode.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from pathlib import Path

_DATA = Path(__file__).resolve().parent / "data" / "loar_shop.json"
_FILES = Path(__file__).resolve().parent / "downloads"
_FILE_NAME = re.compile(r"^draft-[a-z0-9-]+\.txt$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_CODE = re.compile(r"^[A-Za-z0-9]{0,20}$")

_lock = threading.Lock()
_state: dict | None = None


class CommerceError(ValueError):
    pass


def _fresh() -> dict:
    seed = json.loads(_DATA.read_text(encoding="utf-8"))
    variants = {}
    products = []
    for product in seed["products"]:
        item = {
            "id": product["id"],
            "title": product["title"],
            "draft": True,
            "collection": product["collection"],
            "image": product["image"],
            "description": product["description"],
            "variants": [],
        }
        for variant in product["variants"]:
            stored = {
                "id": variant["id"],
                "product_id": product["id"],
                "product_title": product["title"],
                "title": variant["title"],
                "price": float(variant["price"]),
                "sku": variant["sku"],
                "inventory": int(variant["inventory"]),
                "digital": True,
                "file": variant["file"],
            }
            variants[stored["id"]] = stored
            item["variants"].append(stored)
        products.append(item)
    return {
        "currency": seed["currency"],
        "tax_rate": float(seed["tax_rate"]),
        "digital_shipping": float(seed["digital_shipping"]),
        "discounts": {item["code"].upper(): int(item["percent"]) for item in seed["discounts"]},
        "collections": list(seed["collections"]),
        "products": products,
        "variants": variants,
        "orders": [],
        "customers": {},
        "downloads": {},
        "next_number": 1001,
    }


def reset() -> None:
    global _state
    with _lock:
        _state = _fresh()


def _live() -> dict:
    global _state
    if _state is None:
        _state = _fresh()
    return _state


def snapshot() -> dict:
    with _lock:
        data = _live()
        return {
            "currency": data["currency"],
            "tax_rate": data["tax_rate"],
            "digital_shipping": data["digital_shipping"],
            "collections": data["collections"],
            "products": [
                {
                    "id": product["id"],
                    "title": product["title"],
                    "draft": True,
                    "collection": product["collection"],
                    "image": product["image"],
                    "description": product["description"],
                    "variants": [
                        {
                            "id": variant["id"],
                            "title": variant["title"],
                            "price": variant["price"],
                            "sku": variant["sku"],
                            "inventory": variant["inventory"],
                            "digital": True,
                        }
                        for variant in product["variants"]
                    ],
                }
                for product in data["products"]
            ],
            "discount_codes": sorted(data["discounts"]),
        }


def _money(value: float) -> float:
    return round(float(value) + 1e-9, 2)


def quote(lines: list[dict], discount_code: str = "") -> dict:
    """Price a cart. `lines` is a list of {variant_id, qty}."""
    with _lock:
        data = _live()
        code = (discount_code or "").strip().upper()
        if code and not _CODE.fullmatch(code):
            raise CommerceError("Discount code is not valid")
        percent = data["discounts"].get(code, 0) if code else 0
        if code and percent == 0:
            raise CommerceError("Discount code is not valid")
        priced = []
        subtotal = 0.0
        for line in lines:
            variant_id = str(line.get("variant_id") or "")
            variant = data["variants"].get(variant_id)
            if not variant:
                raise CommerceError("Unknown variant")
            try:
                qty = int(line.get("qty"))
            except (TypeError, ValueError) as exc:
                raise CommerceError("Quantity is not valid") from exc
            if qty < 1 or qty > 9:
                raise CommerceError("Quantity is not valid")
            if qty > variant["inventory"]:
                raise CommerceError(f"{variant['product_title']} is out of stock")
            line_total = _money(variant["price"] * qty)
            subtotal += line_total
            priced.append(
                {
                    "variant_id": variant_id,
                    "title": variant["product_title"],
                    "variant": variant["title"],
                    "qty": qty,
                    "unit_price": variant["price"],
                    "line_total": line_total,
                    "digital": True,
                }
            )
        if not priced:
            raise CommerceError("The cart is empty")
        subtotal = _money(subtotal)
        discount = _money(subtotal * percent / 100)
        taxable = _money(subtotal - discount)
        tax = _money(taxable * data["tax_rate"])
        shipping = _money(data["digital_shipping"])
        total = _money(taxable + tax + shipping)
        return {
            "lines": priced,
            "currency": data["currency"],
            "discount_code": code,
            "discount_percent": percent,
            "subtotal": subtotal,
            "discount": discount,
            "tax": tax,
            "shipping": shipping,
            "total": total,
        }


def _customer(data: dict, name: str, email: str) -> dict:
    key = email.lower()
    found = data["customers"].get(key)
    if found:
        found["name"] = name
        found["orders"] = found.get("orders", 0) + 1
        return {"email": key, "name": name}
    data["customers"][key] = {"email": key, "name": name, "orders": 1}
    return {"email": key, "name": name}


def place_order(lines: list[dict], customer: dict, discount_code: str = "", payment: dict | None = None, ttl: int = 3600) -> dict:
    payment = payment or {}
    if not payment.get("accepted"):
        raise CommerceError("Payment was not accepted")
    if payment.get("charged"):
        raise CommerceError("This desk does not record a real charge")
    name = " ".join(str(customer.get("name") or "").split())
    email = str(customer.get("email") or "").strip().lower()
    if not name or len(name) > 80:
        raise CommerceError("Name is required")
    if not _EMAIL.fullmatch(email) or len(email) > 120:
        raise CommerceError("Email is not valid")
    with _lock:
        data = _live()
        priced = _price_unlocked(data, lines, discount_code)
        for line in priced["lines"]:
            variant = data["variants"][line["variant_id"]]
            if line["qty"] > variant["inventory"]:
                raise CommerceError(f"{variant['product_title']} is out of stock")
        for line in priced["lines"]:
            data["variants"][line["variant_id"]]["inventory"] -= line["qty"]
        number = data["next_number"]
        data["next_number"] += 1
        order_id = f"LOAR-{number}"
        buyer = _customer(data, name, email)
        downloads = []
        expires = time.time() + ttl
        for line in priced["lines"]:
            variant = data["variants"][line["variant_id"]]
            token = secrets.token_urlsafe(24)
            data["downloads"][token] = {
                "order_id": order_id,
                "file": variant["file"],
                "expires": expires,
                "revoked": False,
                "title": f"{variant['product_title']} ({variant['title']})",
            }
            downloads.append(
                {
                    "title": f"{variant['product_title']} ({variant['title']})",
                    "path": f"/dl/{token}",
                    "expires": expires,
                }
            )
        order = {
            "id": order_id,
            "draft": True,
            "status": "fulfilled",
            "fulfillment": "delivered",
            "payment": {
                "provider": payment.get("provider") or "demo",
                "charged": False,
                "accepted": True,
            },
            "customer": buyer,
            "lines": priced["lines"],
            "currency": priced["currency"],
            "discount_code": priced["discount_code"],
            "subtotal": priced["subtotal"],
            "discount": priced["discount"],
            "tax": priced["tax"],
            "shipping": priced["shipping"],
            "total": priced["total"],
            "downloads": downloads,
            "created": time.time(),
        }
        data["orders"].append(order)
        return json.loads(json.dumps(order))


def _price_unlocked(data: dict, lines: list[dict], discount_code: str) -> dict:
    """Caller holds the lock."""
    code = (discount_code or "").strip().upper()
    if code and not _CODE.fullmatch(code):
        raise CommerceError("Discount code is not valid")
    percent = data["discounts"].get(code, 0) if code else 0
    if code and percent == 0:
        raise CommerceError("Discount code is not valid")
    priced = []
    subtotal = 0.0
    for line in lines:
        variant = data["variants"].get(str(line.get("variant_id") or ""))
        if not variant:
            raise CommerceError("Unknown variant")
        try:
            qty = int(line.get("qty"))
        except (TypeError, ValueError) as exc:
            raise CommerceError("Quantity is not valid") from exc
        if qty < 1 or qty > 9:
            raise CommerceError("Quantity is not valid")
        line_total = _money(variant["price"] * qty)
        subtotal += line_total
        priced.append(
            {
                "variant_id": variant["id"],
                "title": variant["product_title"],
                "variant": variant["title"],
                "qty": qty,
                "unit_price": variant["price"],
                "line_total": line_total,
                "digital": True,
            }
        )
    if not priced:
        raise CommerceError("The cart is empty")
    subtotal = _money(subtotal)
    discount = _money(subtotal * percent / 100)
    taxable = _money(subtotal - discount)
    tax = _money(taxable * data["tax_rate"])
    shipping = _money(data["digital_shipping"])
    return {
        "lines": priced,
        "currency": data["currency"],
        "discount_code": code,
        "discount_percent": percent,
        "subtotal": subtotal,
        "discount": discount,
        "tax": tax,
        "shipping": shipping,
        "total": _money(taxable + tax + shipping),
    }


def list_orders() -> list[dict]:
    with _lock:
        return json.loads(json.dumps(list(reversed(_live()["orders"]))))


def get_order(order_id: str) -> dict | None:
    if not re.fullmatch(r"LOAR-\d{1,6}", order_id or ""):
        return None
    with _lock:
        for order in _live()["orders"]:
            if order["id"] == order_id:
                return json.loads(json.dumps(order))
    return None


def refund(order_id: str) -> dict:
    if not re.fullmatch(r"LOAR-\d{1,6}", order_id or ""):
        raise CommerceError("Unknown order")
    with _lock:
        data = _live()
        order = next((item for item in data["orders"] if item["id"] == order_id), None)
        if order is None:
            raise CommerceError("Unknown order")
        if order["status"] == "refunded":
            return json.loads(json.dumps(order))
        if order["payment"].get("charged"):
            raise CommerceError("This desk does not refund a real charge")
        for line in order["lines"]:
            variant = data["variants"].get(line["variant_id"])
            if variant:
                variant["inventory"] += line["qty"]
        for record in data["downloads"].values():
            if record["order_id"] == order_id:
                record["revoked"] = True
        order["status"] = "refunded"
        order["fulfillment"] = "refunded"
        order["downloads"] = []
        return json.loads(json.dumps(order))


def resolve_download(token: str) -> tuple[Path, str] | None:
    if not token or len(token) > 200 or not re.fullmatch(r"[A-Za-z0-9_\-]+", token):
        return None
    with _lock:
        record = _live()["downloads"].get(token)
        if not record or record["revoked"] or record["expires"] < time.time():
            return None
        name = record["file"]
        title = record["title"]
    path = download_file(name)
    if path is None:
        return None
    return path, title


def download_file(name: str) -> Path | None:
    if not _FILE_NAME.fullmatch(name or ""):
        return None
    root = _FILES.resolve()
    path = (root / name).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None
    if not path.is_file():
        return None
    return path


def customers() -> list[dict]:
    with _lock:
        return list(_live()["customers"].values())


def inventory_of(variant_id: str) -> int:
    with _lock:
        variant = _live()["variants"].get(variant_id)
        return int(variant["inventory"]) if variant else 0


def daily_brief(channel_blockers: list[str] | None = None) -> dict:
    with _lock:
        data = _live()
        orders = list(data["orders"])
        product_count = len(data["products"])
    paid = [order for order in orders if order["status"] != "refunded"]
    total = round(sum(order["total"] for order in paid), 2)
    return {
        "headline": "LOAR shop on Store Chief",
        "summary": (
            f"{product_count} draft products are on the home store. "
            "Demo checkout does not charge a card. "
            "External marketplaces still cannot sell until payout and tax details are in, and no product file is finished."
        ),
        "draft_products": product_count,
        "orders": len(orders),
        "open_orders": len(paid),
        "demo_total": total,
        "charged": False,
        "channel_blockers": (channel_blockers or [])[:6],
    }
