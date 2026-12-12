"""Competitor quotes and the chief's margin-floor decisions.

The pricing agent may recommend a lower competitive price. The chief is the
only place a final price is chosen, and it will not go under the margin floor.
"""

from __future__ import annotations

from workshop.config import COST_RATIO, MARGIN_FLOOR


def money(value: float) -> str:
    return f"${value:,.2f}"


def competitor_factor(product_id: int) -> float:
    return 0.72 + (int(product_id) % 5) * 0.05


def quote(list_price: float, product_id: int) -> dict:
    cost = round(float(list_price) * COST_RATIO, 2)
    floor = round(cost / (1 - MARGIN_FLOOR), 2)
    competitor = round(float(list_price) * competitor_factor(product_id), 2)
    recommended = min(competitor, round(float(list_price), 2))
    return {
        "cost": cost,
        "floor_price": floor,
        "competitor_price": competitor,
        "recommended_price": recommended,
    }


def decide(product: dict, cap: float | None) -> dict:
    """Return the chief's decision for one SKU. `final_price` is null when excluded."""
    if product.get("digital"):
        price = round(float(product["price"]), 2)
        minimum = round(float(product.get("price_floor") or 0), 2)
        final = max(price, minimum)
        decision = {
            "id": str(product["id"]),
            "title": product["title"],
            "list_price": price,
            "cost": 0.0,
            "floor_price": minimum,
            "competitor_price": price,
            "recommended_price": price,
            "final_price": final,
            "action": "hold_floor" if final > price + 0.001 else "accept",
            "reason": (
                "Draft price for a digital file. The physical-goods margin floor does not apply. "
                "Nothing is posted, and payout and tax details are still missing."
            ),
            "digital": True,
        }
        if minimum and price + 0.001 < minimum:
            decision["reason"] = (
                f"The platform minimum is {money(minimum)}. The chief held the draft at that minimum. Nothing is posted."
            )
        if cap is not None and final > cap + 0.001:
            decision["action"] = "exclude"
            decision["final_price"] = None
            decision["reason"] = "The draft price is above the brief's cap, so the chief left it off this rack."
        return decision
    quoted = quote(float(product["price"]), int(product["id"]))
    recommended = quoted["recommended_price"]
    floor = quoted["floor_price"]
    decision = {
        "id": str(product["id"]),
        "title": product["title"],
        "list_price": round(float(product["price"]), 2),
        **quoted,
        "final_price": None,
        "action": "exclude",
        "reason": "",
    }
    floor_pct = int(MARGIN_FLOOR * 100)
    if cap is not None and floor > cap + 0.001:
        decision["reason"] = (
            f"Pricing could go to {money(recommended)} against a competitor at "
            f"{money(quoted['competitor_price'])}, but the {floor_pct}% margin floor is "
            f"{money(floor)} (cost {money(quoted['cost'])}) and the brief caps the rack at {money(cap)}. "
            "The chief left it off the rack."
        )
        return decision
    if recommended + 0.001 < floor:
        if cap is not None and floor > cap + 0.001:
            decision["reason"] = "The margin floor sits above the brief's price cap."
            return decision
        decision["action"] = "hold_floor"
        decision["final_price"] = floor
        decision["reason"] = (
            f"Pricing recommended {money(recommended)} to beat a competitor at "
            f"{money(quoted['competitor_price'])}. That misses the {floor_pct}% floor of "
            f"{money(floor)} (cost {money(quoted['cost'])}). The chief held the price at the floor."
        )
        return decision
    final = recommended
    if cap is not None and final > cap + 0.001:
        decision["reason"] = (
            f"The competitive price {money(final)} is still above the brief's cap of {money(cap)}."
        )
        return decision
    decision["action"] = "accept"
    decision["final_price"] = final
    decision["reason"] = (
        f"Competitive price {money(final)} clears the {floor_pct}% margin floor of {money(floor)}."
    )
    return decision


def score_product(product: dict, keywords: list[str], categories: list[str], cap: float | None) -> float:
    text = f"{product['title']} {product['description']} {product['category']}".lower()
    score = 0.0
    for keyword in keywords:
        if keyword and keyword in text:
            score += 4.0
    if product["category"] in categories:
        score += 3.0
    if cap is not None and float(product["price"]) <= cap + 0.001:
        score += 1.0
    score += float(product.get("rating") or 0) / 5.0
    return score


def is_on_brief(product: dict, keywords: list[str], categories: list[str]) -> bool:
    text = f"{product['title']} {product['category']}".lower()
    if any(keyword in text for keyword in keywords if len(keyword) > 3):
        return True
    return bool(categories) and product["category"] in categories and any(
        keyword in product["category"].lower() for keyword in keywords if len(keyword) > 3
    )


def select_candidates(
    products: list[dict],
    keywords: list[str],
    categories: list[str],
    cap: float | None,
    hero_limit: int = 6,
    budget_limit: int = 6,
) -> list[dict]:
    ranked = sorted(
        products,
        key=lambda product: (
            score_product(product, keywords, categories, cap),
            float(product.get("rating") or 0),
        ),
        reverse=True,
    )
    heroes = ranked[:hero_limit]
    if cap is None:
        budget: list[dict] = []
    else:
        under = [product for product in ranked if float(product["price"]) <= cap + 0.001]
        under.sort(key=lambda product: (float(product.get("rating") or 0), -float(product["price"])), reverse=True)
        budget = under[:budget_limit]
    chosen: dict[str, dict] = {}
    for product in heroes + budget:
        chosen[str(product["id"])] = product
    return list(chosen.values())


def assortment_note(accepted: list[dict], keywords: list[str], categories: list[str], cap: float | None) -> str:
    if not accepted:
        return "No SKU cleared both the brief and the 30% margin floor."
    matched = [product for product in accepted if is_on_brief(product, keywords, categories)]
    if matched:
        return (
            f"{len(matched)} of {len(accepted)} rack SKUs match the brief directly. "
            "Every price clears the 30% margin floor."
        )
    cap_txt = money(cap) if cap is not None else "the brief"
    return (
        "No on-brief SKU fits under the cap without breaking the 30% margin floor. "
        f"This rack is the highest-rated in-budget inventory under {cap_txt}, sold as adjacent gifts."
    )
